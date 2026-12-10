import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router.writer_publish import PublicationError, publish_artifacts  # noqa: E402
from router.writer_store import WriterStagingStore, WriterStoreError  # noqa: E402


class WriterStoreAndPublishTests(unittest.TestCase):
    def test_full_staged_lifecycle_keeps_repo_clean_until_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            staging = base / "staging"
            store = WriterStagingStore(staging)

            prep = store.prepare(
                repo_root=repo,
                targets=["src/a.py", "src/b.py"],
                question="Generate two helper modules",
                references=["ref.py"],
            )
            self.assertEqual(prep["state"], "prepared")
            self.assertFalse((repo / "src").exists())

            staged = store.stage_artifacts(
                operation_id=prep["operation_id"],
                artifacts=[
                    {"target": "src/a.py", "content": "def a():\n    return 1\n", "language": "python"},
                    {"target": "src/b.py", "content": "def b():\n    return 2\n", "language": "python"},
                ],
                request_id="req-1",
                model="gpt-6-luna",
            )
            self.assertEqual(staged["state"], "staged")
            self.assertEqual(staged["revision"], 1)
            self.assertFalse((repo / "src").exists())

            preview = store.preview(artifact_id=staged["artifact_id"], session_id="sess-1")
            self.assertIn("def a():", preview["diff"])
            challenge = preview["review_challenge"]["challenge_token"]

            approved = store.approve(
                artifact_id=staged["artifact_id"],
                session_id="sess-1",
                challenge_token=challenge,
                expected_digest=staged["content_sha256"],
            )
            self.assertEqual(approved["state"], "approved")
            self.assertFalse((repo / "src").exists())

            applied = store.apply(
                artifact_id=staged["artifact_id"],
                session_id="sess-1",
                approval_token=approved["approval_token"],
                idempotency_key="apply-1",
            )
            self.assertEqual(applied["state"], "applied")
            self.assertEqual((repo / "src" / "a.py").read_text(encoding="utf-8"), "def a():\n    return 1\n")
            self.assertEqual((repo / "src" / "b.py").read_text(encoding="utf-8"), "def b():\n    return 2\n")

            # Idempotent replay returns recorded receipt cleanly.
            replayed = store.apply(
                artifact_id=staged["artifact_id"],
                session_id="sess-1",
                approval_token=approved["approval_token"],
                idempotency_key="apply-1",
            )
            self.assertEqual(replayed["receipt_id"], applied["receipt_id"])

    def test_revision_bump_invalidates_prior_challenge_and_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            store = WriterStagingStore(base / "staging")

            prep = store.prepare(repo_root=repo, targets=["out.txt"])
            art1 = store.stage_artifacts(
                operation_id=prep["operation_id"],
                artifacts=[{"target": "out.txt", "content": "v1\n"}],
            )
            prev1 = store.preview(artifact_id=art1["artifact_id"], session_id="s1")
            apr1 = store.approve(
                artifact_id=art1["artifact_id"],
                session_id="s1",
                challenge_token=prev1["review_challenge"]["challenge_token"],
                expected_digest=art1["content_sha256"],
            )

            art2 = store.stage_artifacts(
                operation_id=prep["operation_id"],
                artifacts=[{"target": "out.txt", "content": "v2\n"}],
            )
            self.assertEqual(art2["revision"], 2)

            with self.assertRaises(WriterStoreError) as ctx_old:
                store.apply(
                    artifact_id=art1["artifact_id"],
                    session_id="s1",
                    approval_token=apr1["approval_token"],
                )
            self.assertEqual(ctx_old.exception.code, "invalid_state")

            with self.assertRaises(WriterStoreError) as ctx_reuse:
                store.approve(
                    artifact_id=art2["artifact_id"],
                    session_id="s1",
                    challenge_token=prev1["review_challenge"]["challenge_token"],
                    expected_digest=art2["content_sha256"],
                )
            self.assertEqual(ctx_reuse.exception.code, "challenge_invalid")

    def test_session_mismatch_and_expiry_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            store = WriterStagingStore(base / "staging", challenge_ttl_seconds=-1)

            staged = store.stage_direct(
                repo_root=repo,
                artifacts=[{"target": "x.md", "content": "# hello\n"}],
            )
            prev = store.preview(artifact_id=staged["artifact_id"], session_id="sess-a")
            token = prev["review_challenge"]["challenge_token"]

            with self.assertRaises(WriterStoreError) as ctx_sess:
                store.approve(
                    artifact_id=staged["artifact_id"],
                    session_id="sess-b",
                    challenge_token=token,
                    expected_digest=staged["content_sha256"],
                )
            self.assertEqual(ctx_sess.exception.code, "challenge_invalid")

            with self.assertRaises(WriterStoreError) as ctx_exp:
                store.approve(
                    artifact_id=staged["artifact_id"],
                    session_id="sess-a",
                    challenge_token=token,
                    expected_digest=staged["content_sha256"],
                )
            self.assertEqual(ctx_exp.exception.code, "challenge_invalid")

    def test_no_clobber_and_allow_existing_base_hash_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            target = repo / "existing.py"
            target.write_text("old = 1\n", encoding="utf-8")
            store = WriterStagingStore(base / "staging")

            # Default mode refuses pre-existing file.
            with self.assertRaises(WriterStoreError) as ctx_exist:
                store.stage_direct(
                    repo_root=repo,
                    artifacts=[{"target": "existing.py", "content": "new = 2\n"}],
                    allow_existing=False,
                )
            self.assertEqual(ctx_exist.exception.code, "precondition_failed")

            # --allow-existing succeeds only if disk matches prepared base_sha256.
            staged = store.stage_direct(
                repo_root=repo,
                artifacts=[{"target": "existing.py", "content": "new = 2\n"}],
                allow_existing=True,
            )
            prev = store.preview(artifact_id=staged["artifact_id"], session_id="s1")
            apr = store.approve(
                artifact_id=staged["artifact_id"],
                session_id="s1",
                challenge_token=prev["review_challenge"]["challenge_token"],
                expected_digest=staged["content_sha256"],
            )

            # Mutate file concurrently before apply -> must fail cleanly without overwrite.
            target.write_text("concurrent_edit = True\n", encoding="utf-8")
            with self.assertRaises(WriterStoreError) as ctx_stale:
                store.apply(
                    artifact_id=staged["artifact_id"],
                    session_id="s1",
                    approval_token=apr["approval_token"],
                )
            self.assertEqual(ctx_stale.exception.code, "precondition_failed")
            self.assertEqual(target.read_text(encoding="utf-8"), "concurrent_edit = True\n")

    def test_publish_rejects_symlinks_and_rolls_back_partial_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            outside = base / "secret.txt"
            outside.write_text("keep", encoding="utf-8")
            link = repo / "link_dir"
            link.symlink_to(base)

            with self.assertRaises(PublicationError) as ctx_sym:
                publish_artifacts(
                    repo_root=repo,
                    artifacts=[{"target": "link_dir/secret.txt", "content": "evil"}],
                    expected_base_state={"link_dir/secret.txt": {"exists": False, "base_sha256": None}},
                )
            self.assertEqual(ctx_sym.exception.code, "unsafe_target")

            # Partial batch failure rolls back first newly created file.
            with mock.patch("router.writer_publish.compute_file_sha256", side_effect=["bad_hash"]):
                with self.assertRaises(PublicationError):
                    publish_artifacts(
                        repo_root=repo,
                        artifacts=[
                            {"target": "one.py", "content": "x = 1\n"},
                            {"target": "two.py", "content": "y = 2\n"},
                        ],
                        expected_base_state={
                            "one.py": {"exists": False, "base_sha256": None},
                            "two.py": {"exists": False, "base_sha256": None},
                        },
                    )
            self.assertFalse((repo / "one.py").exists())
            self.assertFalse((repo / "two.py").exists())


if __name__ == "__main__":
    unittest.main()
