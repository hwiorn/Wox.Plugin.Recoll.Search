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
        self.assertEqual(result.title, "[Default] Sample Document")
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


if __name__ == "__main__":
    unittest.main()
