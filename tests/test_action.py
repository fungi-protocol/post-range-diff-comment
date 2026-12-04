import json
import os
import pathlib
import subprocess
import tempfile
import unittest

from test_outdated import comment

ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGE = os.environ.get("POST_RANGE_DIFF_EXECUTABLE")
COMMENT_URL = "https://github.com/test/repo/pull/1#issuecomment-1"


class ActionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.origin = self.root / "origin"
        self.env = dict(
            os.environ,
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.com",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.com",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
        )
        self.git("init", "-q", "-b", "main", str(self.origin), cwd=self.root)
        self.commit("base\n", "base")
        self.git("checkout", "-q", "-b", "topic")
        self.before = self.commit("old\n", "change")
        self.git("branch", "old", self.before)
        self.after = self.commit("new\n", "change", amend=True)

    def git(self, *args, cwd=None):
        return subprocess.check_output(
            ["git", *args], cwd=cwd or self.origin, env=self.env, text=True
        ).strip()

    def commit(self, content, message, amend=False, path="file"):
        (self.origin / path).write_text(content)
        self.git("add", path)
        self.git("commit", "-q", "-m", message, *(["--amend"] if amend else []))
        return self.git("rev-parse", "HEAD")

    def run_action(
        self,
        *,
        shallow=False,
        packaged=False,
        forced=True,
        base_ref="main",
        rewound=(),
        comments=None,
        post_fails=False,
        wrap_width="",
        skip_unchanged="true",
        racer=None,
        racer_last=False,
        hide_after_days="3",
        posts=None,
        delete_fails=False,
    ):
        # Stands in for GitHub: the old tips of the base branch, the comments
        # of the pull request, a record of the ones it was asked to hide or
        # delete, and a racer that posts the same push first, or right after.
        stub = self.root / "stub"
        stub.mkdir()
        (stub / "comments").write_text(
            "".join(json.dumps(c) + "\n" for c in comments or ())
        )
        (stub / "racer").write_text(json.dumps(racer) + "\n" if racer else "")
        (stub / "new").write_text(json.dumps(self.same_push("NEW")) + "\n")
        order = ("new", "racer") if racer_last else ("racer", "new")
        files = " ".join(f'"{stub}/{name}"' for name in order)
        post = (
            "exit 1"
            if post_fails
            else f'cat {files} >>"{stub}/comments"; echo NEW {COMMENT_URL}'
        )
        gh = stub / "gh"
        gh.write_text(f"""#!/bin/sh
case "$*" in
*minimizeComment*) echo "$*" >>"{stub}/hidden" ;;
*deleteIssueComment*) echo "$*" >>"{stub}/deleted"{"; exit 1" if delete_fails else ""} ;;
*graphql*) cat "{stub}/comments" ;;
*/activity*) printf '%s\\n' {" ".join(rewound)} ;;
*) {post} ;;
esac
""")
        gh.chmod(0o755)
        posting = comments is not None
        checkout = self.root / "checkout"
        self.git(
            "clone",
            "-q",
            *(["--depth=1"] if shallow else []),
            self.origin.as_uri(),
            str(checkout),
            cwd=self.root,
        )
        output = self.root / "output"
        summary = self.root / "summary"
        env = dict(
            self.env,
            BEFORE=self.before,
            AFTER=self.after,
            BASE_REF=base_ref,
            PR_NUMBER="1",
            GITHUB_REPOSITORY="test/repo",
            GITHUB_SERVER_URL="https://github.com",
            GITHUB_OUTPUT=str(output),
            GITHUB_STEP_SUMMARY=str(summary),
            POST_COMMENT=str(posting).lower(),
            GH_TOKEN="token",
            HIDE_AFTER_DAYS=hide_after_days,
            WRAP_WIDTH=wrap_width,
            SKIP_UNCHANGED=skip_unchanged,
            PATH=f"{stub}{os.pathsep}{os.environ['PATH']}",
        )
        command = (
            [PACKAGE]
            if packaged
            else ["bash", str(ROOT / "post-range-diff-comment.sh")]
        )
        result = subprocess.run(
            command,
            cwd=checkout,
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, int(post_fails), result.stderr)
        self.assertTrue(output.exists(), result.stderr)
        if posts is None:
            posts = posting and not post_fails
        posted = f"comment-url={COMMENT_URL}\n" if posts else ""
        self.assertEqual(output.read_text(), f"forced={str(forced).lower()}\n{posted}")
        if not forced:
            self.assertFalse(summary.exists())
        elif not posting:
            self.assertIn("<b>range-diff</b>", result.stdout)
            self.assertIn(self.before, result.stdout)
            self.assertIn(self.after, result.stdout)
            if not wrap_width:
                self.assertTrue(result.stdout.endswith(summary.read_text()))
        return result.stdout

    def same_push(self, node_id):
        return comment(
            node_id,
            "2999-01-01T00:00:00Z",
            body=f"<!-- post-range-diff-comment before={self.before} after={self.after} -->",
        )

    def test_force_push_full_checkout(self):
        out = self.run_action()
        self.assertIn("; 1 commit; same base <a", out)
        self.assertIn("</a> +1 -1 1f < -:", out)

    def test_rebase_onto_newer_base(self):
        self.git("checkout", "-q", "main")
        self.commit("other\n", "advance base", path="other")
        self.git("checkout", "-q", "topic")
        self.git("rebase", "-q", "main")
        self.after = self.git("rev-parse", "HEAD")
        self.assertIn("(descendant, 1 commit ahead)", self.run_action())

    def test_rewritten_parent_in_a_stack(self):
        self.git("checkout", "-q", "-b", "child")
        self.before = self.commit("child\n", "child", path="child")
        self.git("checkout", "-q", "topic")
        old_parent = self.after
        new_parent = self.commit("newer\n", "change", amend=True)
        self.git("checkout", "-q", "child")
        self.git("rebase", "-q", "--onto", "topic", "child~1")
        self.after = self.git("rev-parse", "HEAD")
        collected = "0123456789" * 4
        out = self.run_action(base_ref="topic", rewound=[collected, old_parent])
        self.assertIn(f"git range-diff {old_parent[:7]}", out)
        self.assertIn("1 unchanged; 1 commit; base <a", out)
        self.assertIn(f'{new_parent}">', out)
        self.assertIn("(diverged, 1 ahead and 1 behind)", out)

    def test_unrelated_base_is_not_described(self):
        self.git("checkout", "-q", "main")
        self.commit("rewritten\n", "base", amend=True, path="other")
        self.git("checkout", "-q", "topic")
        self.git("rebase", "-q", "--onto", "main", "topic~1")
        self.after = self.git("rev-parse", "HEAD")
        self.assertNotIn("base <a", self.run_action())

    def test_series_an_old_base_tip_contained(self):
        self.git("checkout", "-q", "-b", "child")
        self.before = self.commit("child\n", "child", path="child")
        self.git("branch", "merged", self.before)
        self.after = self.commit("child again\n", "child", amend=True, path="child")
        self.run_action(base_ref="topic", rewound=[self.before])

    def test_old_range_diff_comments_are_hidden(self):
        old = comment("OLD", "2000-01-01T00:00:00Z")
        new = comment("NEW", "2999-01-01T00:00:00Z")
        self.run_action(comments=[old, new])
        hidden = (self.root / "stub" / "hidden").read_text()
        self.assertIn("id=OLD", hidden)
        self.assertNotIn("id=NEW", hidden)

    def test_the_posted_comment_is_never_hidden(self):
        self.run_action(comments=[comment("NEW", "2000-01-01T00:00:00Z")])
        self.assertFalse((self.root / "stub" / "hidden").exists())

    def test_a_failed_post_hides_nothing(self):
        old = comment("OLD", "2000-01-01T00:00:00Z")
        self.run_action(comments=[old], post_fails=True)
        self.assertFalse((self.root / "stub" / "hidden").exists())

    def test_a_push_already_posted_is_not_posted_again(self):
        self.run_action(comments=[self.same_push("FIRST")], posts=False)
        comments = (self.root / "stub" / "comments").read_text()
        self.assertNotIn('"NEW"', comments)

    def test_the_later_of_two_racing_posts_is_deleted(self):
        self.run_action(comments=[], racer=self.same_push("FIRST"), posts=False)
        deleted = (self.root / "stub" / "deleted").read_text()
        self.assertIn("id=NEW", deleted)
        self.assertFalse((self.root / "stub" / "hidden").exists())

    def test_a_duplicate_that_cannot_be_deleted_is_hidden(self):
        self.run_action(
            comments=[], racer=self.same_push("FIRST"), posts=False, delete_fails=True
        )
        hidden = (self.root / "stub" / "hidden").read_text()
        self.assertIn("id=NEW", hidden)
        self.assertIn("DUPLICATE", hidden)
        self.assertNotIn("id=FIRST", hidden)

    def test_a_racing_post_is_left_for_its_run_to_delete(self):
        later = comment(
            "LATER",
            "2000-01-01T00:00:00Z",
            body=f"<!-- post-range-diff-comment before={self.before} after={self.after} -->",
            databaseId=10**9,
        )
        old = comment("OLD", "2000-01-01T00:00:00Z")
        self.run_action(
            comments=[old], racer=later, racer_last=True, hide_after_days="0"
        )
        hidden = (self.root / "stub" / "hidden").read_text()
        self.assertIn("id=OLD", hidden)
        self.assertNotIn("id=LATER", hidden)

    def test_another_push_does_not_count_as_posted(self):
        self.run_action(comments=[comment("OTHER", "2999-01-01T00:00:00Z")])
        self.assertFalse((self.root / "stub" / "deleted").exists())

    def rebase_unchanged(self):
        self.git("checkout", "-q", "main")
        self.commit("other\n", "advance base", path="other")
        self.git("checkout", "-q", "old")
        self.git("rebase", "-q", "main")
        self.after = self.git("rev-parse", "HEAD")

    def test_an_unchanged_series_is_not_posted(self):
        self.rebase_unchanged()
        self.run_action(comments=[], posts=False)
        self.assertEqual((self.root / "stub" / "comments").read_text(), "")

    def test_skip_unchanged_false_posts_it(self):
        self.rebase_unchanged()
        self.run_action(comments=[], skip_unchanged="false")

    def test_a_reordered_series_is_posted(self):
        self.git("checkout", "-q", "old")
        self.commit("one\n", "first", path="one")
        self.before = self.commit("two\n", "second", path="two")
        self.git("checkout", "-q", "-B", "topic", "old~2")
        self.git("cherry-pick", "old", "old~1")
        self.after = self.git("rev-parse", "HEAD")
        self.run_action(comments=[])

    def test_wrap_width_reaches_the_comment(self):
        self.after = self.commit("old\n" + "x" * 40 + "\n", "change", amend=True)
        out = self.run_action(wrap_width="20")
        self.assertIn("\n++" + "x" * 18 + "\n++" + "x" * 18 + "\n++xxxx\n", out)
        summary = (self.root / "summary").read_text()
        self.assertIn("\n++" + "x" * 40 + "\n", summary)

    def test_force_push_shallow_checkout(self):
        self.run_action(shallow=True)

    def test_fast_forward_is_skipped(self):
        self.before = self.after
        self.after = self.commit("next\n", "next")
        self.run_action(forced=False)

    @unittest.skipUnless(PACKAGE, "installed package not supplied")
    def test_installed_package_full_checkout(self):
        self.run_action(packaged=True)

    @unittest.skipUnless(PACKAGE, "installed package not supplied")
    def test_installed_package_shallow_checkout(self):
        self.run_action(packaged=True, shallow=True)


if __name__ == "__main__":
    unittest.main()
