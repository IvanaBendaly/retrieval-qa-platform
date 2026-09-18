import base64
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.github_import import GitHubClient, GitHubError


class GitHubClientTests(unittest.TestCase):
    def setUp(self):
        self.client = GitHubClient()
        self.repository = SimpleNamespace(owner="acme", name="example", default_branch="feature/one")

    def test_snapshot_pins_commit_and_rejects_truncated_tree(self):
        sha = "a" * 40
        with patch.object(self.client, "get", side_effect=[{"private": False}, {"sha": sha}, {"truncated": False, "tree": []}]) as get:
            self.assertEqual(self.client.snapshot(self.repository), (sha, []))
            self.assertIn("feature%2Fone", get.call_args_list[1].args[0])
            self.assertIn(sha, get.call_args_list[2].args[0])
        with patch.object(self.client, "get", side_effect=[{"private": False}, {"sha": sha}, {"truncated": True, "tree": []}]):
            with self.assertRaises(GitHubError):
                self.client.snapshot(self.repository)

    def test_private_repository_and_unsafe_repository_are_rejected(self):
        with patch.object(self.client, "get", return_value={"private": True}):
            with self.assertRaises(GitHubError):
                self.client.snapshot(self.repository)
        self.repository.owner = "../evil"
        with self.assertRaises(GitHubError):
            self.client.snapshot(self.repository)

    def test_blob_integrity_and_malformed_encoding(self):
        content = b"print('hello')"
        sha = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
        with patch.object(self.client, "get", return_value={"encoding": "base64", "content": base64.b64encode(content).decode()}):
            self.assertEqual(self.client.blob(self.repository, sha), content)
            with self.assertRaises(GitHubError):
                self.client.blob(self.repository, "b" * 40)
        with patch.object(self.client, "get", return_value={"encoding": "base64", "content": "%%invalid"}):
            with self.assertRaises(GitHubError):
                self.client.blob(self.repository, sha)
