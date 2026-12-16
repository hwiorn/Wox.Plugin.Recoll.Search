import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from wox_plugin import ActionContext, Context, PluginInitParams, Query

from src.main import RecollSearchPlugin


class TestRecollSearchPlugin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.plugin = RecollSearchPlugin()
        self.api = MagicMock()
        self.api.notify = AsyncMock()
        self.api.log = AsyncMock()
        settings = {
            "recoll_path": "/usr/local/bin/recollq",
            "extra_flags": "-a",
            "profiles": json.dumps([{"profile": "Default", "recoll-config": "~/.recoll"}]),
        }
        self.api.get_setting = AsyncMock(side_effect=lambda _ctx, key: settings.get(key, ""))
        self.api.on_setting_changed = AsyncMock()
        with (
            patch("src.main.os.path.isfile", return_value=True),
            patch("src.main.os.access", return_value=True),
        ):
            await self.plugin.init(Context.new(), PluginInitParams(api=self.api, plugin_directory="/tmp"))

    async def test_query_returns_wox_0_0_97_compatible_results(self) -> None:
        recoll_stdout = (
            "url = file:///tmp/sample.pdf\n"
            "filename = sample.pdf\n"
            "title = Sample Document\n"
            "author = Alice\n"
            "mimetype = application/pdf\n"
            "abstract = Sample document abstract\n"
        )
        fake_proc = MagicMock(returncode=0, stdout=recoll_stdout, stderr="")

        query = MagicMock(spec=Query)
        query.search = "sample"

        with (
            patch("src.main.os.path.exists", return_value=True),
            patch("src.main.subprocess.run", return_value=fake_proc),
        ):
            results = await self.plugin.query(Context.new(), query)

        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.title, "[Default] sample.pdf — Sample Document")
        self.assertEqual(result.actions[0].context_data, {"url": "file:///tmp/sample.pdf"})
        self.assertEqual(result.actions[1].context_data, {"url": "file:///tmp/sample.pdf"})

        ctx = Context.new()
        action_ctx = ActionContext(result_id="", result_action_id="", context_data=result.actions[0].context_data)
        with (
            patch("src.main.os.path.exists", return_value=True),
            patch("src.main.platform.system", return_value="Darwin"),
            patch("src.main.subprocess.Popen") as mock_open,
        ):
            await self.plugin.open_path_action(ctx, action_ctx)
            mock_open.assert_called_once_with(["open", "/tmp/sample.pdf"])

    async def test_annex_shadow_reads_untruncated_path_and_body_preview(self) -> None:
        import gzip
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            annex_root = os.path.join(tmpdir, "annex")
            rel_path = "PROJECT/2026_11_RAP/261111_도메인평가_운영Copilot_v1.0_요약본.pptx"
            real_file = os.path.join(annex_root, rel_path)
            os.makedirs(os.path.dirname(real_file), exist_ok=True)
            with open(real_file, "w", encoding="utf-8") as f:
                f.write("dummy")

            shadow_dir = os.path.join(tmpdir, "annex-recoll", "shadow", "59")
            os.makedirs(shadow_dir, exist_ok=True)
            shadow_file = os.path.join(shadow_dir, "SHA256E-s123--abc.pptx.txt.gz")
            with gzip.open(shadow_file, "wt", encoding="utf-8") as gz:
                gz.write(
                    f"X-Annex-Key: SHA256E-s123--abc.pptx\n"
                    f"X-Annex-Path: {rel_path}\n"
                    f"X-Annex-Status: fulltext\n"
                    f"X-Annex-Tokens: PROJECT RAP pptx\n\n"
                    f"RAPEECH TFT 3차 회의 요약본: 도메인 평가와 운영 Copilot 핵심 내용입니다.\n"
                )

            # Recoll truncates abstract mid-path!
            recoll_stdout = (
                f"text/plain\t[file://{shadow_file}]\t[SHA256E-s123--abc.pptx.txt.gz]\t1000\tbytes\n"
                f"url = file://{shadow_file}\n"
                f"filename = SHA256E-s123--abc.pptx.txt.gz\n"
                f"abstract = X-Annex-Key: SHA256E-s123--abc.pptx X-Annex-Path: PROJECT/2026_11_RAP/261111_도메인평가\n"
            )
            fake_proc = MagicMock(returncode=0, stdout=recoll_stdout, stderr="")
            query = MagicMock(spec=Query)
            query.search = "Copilot"

            self.plugin.profiles = [{"profile": "Default", "recoll-config": tmpdir}]
            with (
                patch.dict(os.environ, {"ANNEX_ROOT": annex_root}),
                patch("src.main.subprocess.run", return_value=fake_proc),
            ):
                results = await self.plugin.query(Context.new(), query)

            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertEqual(res.title, "[Default] 261111_도메인평가_운영Copilot_v1.0_요약본.pptx")
            self.assertEqual(res.actions[0].context_data["url"], f"file://{real_file}")
            self.assertIn("도메인 평가와 운영 Copilot", res.preview.preview_data)
            self.assertNotIn("X-Annex-Key:", res.preview.preview_data)

    async def test_open_path_auto_fetches_archived_annex_symlink(self) -> None:
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            annex_root = os.path.join(tmpdir, "annex")
            os.makedirs(annex_root, exist_ok=True)
            archived_link = os.path.join(annex_root, "doc.pdf")
            os.symlink(".git/annex/objects/missing-target", archived_link)

            ctx = Context.new()
            action_ctx = ActionContext(result_id="", result_action_id="", context_data={"url": f"file://{archived_link}"})

            def fake_annex_get(*_args: object, **_kwargs: object) -> MagicMock:
                os.unlink(archived_link)
                with open(archived_link, "w", encoding="utf-8") as f:
                    f.write("fetched")
                return MagicMock(returncode=0, stdout="", stderr="")

            with (
                patch.dict(os.environ, {"ANNEX_ROOT": annex_root}),
                patch("src.main.subprocess.run", side_effect=fake_annex_get) as mock_get,
                patch("src.main.platform.system", return_value="Darwin"),
                patch("src.main.subprocess.Popen") as mock_open,
            ):
                await self.plugin.open_path_action(ctx, action_ctx)
                mock_get.assert_called_once()
                mock_open.assert_called_once_with(["open", archived_link])

    async def test_display_title_strips_full_path_and_compacts_long_dir(self) -> None:
        self.assertEqual(
            self.plugin._format_display_title(
                "PROJECT/2026_11_RAP/261112_TF/report.pptx",
                "report.pptx",
                "/Users/gglee/annex/PROJECT/2026_11_RAP/261112_TF/report.pptx",
            ),
            "report.pptx",
        )
        compact = self.plugin._compact_dir(
            "PROJECT/2026_11_RAP_AGENTIC_AI_맞춤_제품_수행안_기획_TFT/261112_TF_3차회의_도메인평가"
        )
        self.assertEqual(compact, "PROJECT/…/261112_TF_3차회의_도메인평가")

    async def test_multi_profile_results_interleave_so_annex_is_never_starved(self) -> None:
        self.plugin.profiles = [
            {"profile": "System", "recoll-config": "/tmp/sys"},
            {"profile": "Annex", "recoll-config": "/tmp/annex"},
        ]
        self.plugin.max_lines = 6

        def fake_search(profile: dict[str, str], _query: str, limit: int) -> list[dict[str, object]]:
            name = profile["profile"]
            return [
                {
                    "error": False,
                    "profile": name,
                    "config_path": profile["recoll-config"],
                    "url": f"file:///tmp/{name}-{i}.txt",
                    "filename": f"{name}-{i}.txt",
                    "title": f"{name}-{i}.txt",
                    "author": "",
                    "mtime": "",
                    "fmtime": "",
                    "mimetype": "text/plain",
                    "abstract": f"body {name} {i}",
                    "annex_rel_path": "",
                    "annex_archived": False,
                }
                for i in range(limit)
            ]

        query = MagicMock(spec=Query)
        query.search = "rapeech"
        with patch.object(self.plugin, "_search_recoll", side_effect=fake_search):
            results = await self.plugin.query(Context.new(), query)

        titles = [r.title for r in results]
        self.assertEqual(len(titles), 6)
        self.assertEqual(
            titles,
            [
                "[System] System-0.txt",
                "[Annex] Annex-0.txt",
                "[System] System-1.txt",
                "[Annex] Annex-1.txt",
                "[System] System-2.txt",
                "[Annex] Annex-2.txt",
            ],
        )


if __name__ == "__main__":
    unittest.main()
