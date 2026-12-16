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

    async def test_multi_profile_results_sort_by_highest_relevancy_and_body(self) -> None:
        self.plugin.profiles = [
            {"profile": "System", "recoll-config": "/tmp/sys"},
            {"profile": "Annex", "recoll-config": "/tmp/annex"},
        ]
        self.plugin.max_lines = 40

        def fake_search(profile: dict[str, str], _query: str, _limit: int) -> list[dict[str, object]]:
            if profile["profile"] == "System":
                return [
                    {
                        "error": False,
                        "profile": "System",
                        "config_path": "/tmp/sys",
                        "url": "file:///tmp/sys-low.txt",
                        "filename": "sys-low.txt",
                        "title": "sys-low.txt",
                        "author": "",
                        "mtime": "100",
                        "fmtime": "100",
                        "mtime_int": 100,
                        "relevancy": 70.0,
                        "rank_index": 0,
                        "mimetype": "text/plain",
                        "abstract": "system text",
                        "annex_rel_path": "",
                        "annex_archived": False,
                    }
                ]
            return [
                {
                    "error": False,
                    "profile": "Annex",
                    "config_path": "/tmp/annex",
                    "url": "file:///tmp/annex-meta.svg",
                    "filename": "annex-meta.svg",
                    "title": "annex-meta.svg",
                    "author": "",
                    "mtime": "200",
                    "fmtime": "200",
                    "mtime_int": 200,
                    "relevancy": 100.0,
                    "rank_index": 0,
                    "mimetype": "text/plain",
                    "abstract": "",
                    "annex_rel_path": "RESOURCE/annex-meta.svg",
                    "annex_archived": False,
                },
                {
                    "error": False,
                    "profile": "Annex",
                    "config_path": "/tmp/annex",
                    "url": "file:///tmp/annex-doc.pptx",
                    "filename": "annex-doc.pptx",
                    "title": "annex-doc.pptx",
                    "author": "",
                    "mtime": "150",
                    "fmtime": "150",
                    "mtime_int": 150,
                    "relevancy": 100.0,
                    "rank_index": 1,
                    "mimetype": "text/plain",
                    "abstract": "실제 발표자료 본문",
                    "annex_rel_path": "PROJECT/annex-doc.pptx",
                    "annex_archived": False,
                },
            ]

        query = MagicMock(spec=Query)
        query.search = "rapeech"
        with patch.object(self.plugin, "_search_recoll", side_effect=fake_search):
            results = await self.plugin.query(Context.new(), query)

        titles = [r.title for r in results]
        # Highest relevancy first; on tie (100%), document with fulltext body ranks above metadata-only
        self.assertEqual(
            titles,
            [
                "[Annex] annex-doc.pptx",
                "[Annex] annex-meta.svg",
                "[System] sys-low.txt",
            ],
        )


if __name__ == "__main__":
    unittest.main()
