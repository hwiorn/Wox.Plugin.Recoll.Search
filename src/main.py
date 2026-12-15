import json
import os
import platform
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from wox_plugin import (
    ActionContext,
    Context,
    Plugin,
    PluginInitParams,
    PublicAPI,
    Query,
    Result,
    ResultAction,
    WoxImage,
    WoxImageType,
    WoxPreview,
    WoxPreviewType,
)


class RecollSearchPlugin(Plugin):
    api: PublicAPI
    profiles: List[Dict[str, str]]
    max_lines: int
    recoll_cmd: Optional[str]
    extra_flags: str

    async def init(self, ctx: Context, init_params: PluginInitParams) -> None:
        self.api = init_params.api

        # Initialize all attributes with default values first
        self.profiles = []
        self.recoll_cmd = None
        self.extra_flags = ""
        self.max_lines = 10

        await self._load_settings(ctx)

        if hasattr(self.api, "on_setting_changed"):
            try:
                await self.api.on_setting_changed(ctx, self._on_setting_changed)
            except Exception:
                pass

    async def _on_setting_changed(self, ctx: Context, key: str, value: str) -> None:
        if key in ("recoll_path", "extra_flags", "profiles", "recoll_config"):
            await self._load_settings(ctx)

    async def _load_settings(self, ctx: Context) -> None:
        recoll_path_config = ""
        extra_flags = ""
        profiles: list[dict[str, str]] = []

        # 1. Load structured Wox 2.5.x settings (filePath / textbox / table)
        try:
            raw_path = await self.api.get_setting(ctx, "recoll_path")
            if isinstance(raw_path, str):
                recoll_path_config = raw_path.strip()
        except Exception:
            pass

        try:
            raw_flags = await self.api.get_setting(ctx, "extra_flags")
            if isinstance(raw_flags, str):
                extra_flags = raw_flags.strip()
        except Exception:
            pass

        try:
            raw_profiles = await self.api.get_setting(ctx, "profiles")
            if isinstance(raw_profiles, str) and raw_profiles.strip():
                parsed = json.loads(raw_profiles)
                if isinstance(parsed, list):
                    profiles = [p for p in parsed if isinstance(p, dict) and p.get("recoll-config")]
        except Exception:
            pass

        # 2. Fallback to legacy single JSON `recoll_config` setting if structured profiles are empty
        if not profiles:
            try:
                config_json = await self.api.get_setting(ctx, "recoll_config")
                if isinstance(config_json, str) and config_json.strip():
                    config = json.loads(config_json)
                    if isinstance(config, dict):
                        recoll_path_config = recoll_path_config or str(config.get("recoll-path", ""))
                        extra_flags = extra_flags or str(config.get("extra-flags", ""))
                        legacy_profiles = config.get("profiles", [])
                        if isinstance(legacy_profiles, list):
                            profiles = [p for p in legacy_profiles if isinstance(p, dict) and p.get("recoll-config")]
            except Exception:
                pass

        self.extra_flags = extra_flags
        self.recoll_cmd = self._find_command(recoll_path_config, "recollq")
        self.profiles = profiles

    def _find_command(self, config_path: str, command_name: str) -> Optional[str]:
        """Find command using configured path or shutil.which

        Args:
            config_path: Path from configuration (can be empty)
            command_name: Command name to search for

        Returns:
            Full path to command or None if not found
        """
        # Expand path if provided; fall back to PATH / well-known locations on other OSes
        if config_path and config_path.strip():
            expanded_path = os.path.expanduser(os.path.expandvars(config_path))
            if os.path.isfile(expanded_path) and os.access(expanded_path, os.X_OK):
                return expanded_path

        found = shutil.which(command_name)
        if found:
            return found

        for candidate in (
            f"/Applications/Recoll.app/Contents/MacOS/{command_name}",
            f"/home/linuxbrew/.linuxbrew/bin/{command_name}",
            f"/opt/homebrew/bin/{command_name}",
            f"/usr/bin/{command_name}",
            os.path.expanduser(f"~/.local/bin/{command_name}"),
        ):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return None

    def _expand_path(self, path: str) -> str:
        """Expand ~ and environment variables in path"""
        return os.path.expanduser(os.path.expandvars(path))

    def _format_query(self, query: str) -> str:
        """Format query for Recoll - pass through as-is since Recoll handles natural language queries"""
        return query.strip()

    def _search_recoll(self, profile: Dict[str, str], query: str, limit: int) -> List[Dict[str, Any]]:
        """Execute recollq search for a single profile"""
        config_path = self._expand_path(profile["recoll-config"])
        profile_name = profile.get("profile", "Default")

        # Check if recollq command is available
        if not self.recoll_cmd:
            return [{"error": True, "profile": profile_name, "message": "Recollq command not found. Please install recoll."}]

        # Check if config directory exists
        if not os.path.exists(config_path):
            return [{"error": True, "profile": profile_name, "message": f"Config directory not found: {config_path}"}]

        # Format the query
        formatted_query = self._format_query(query)

        # Build recollq command
        # -c: config directory, -n: max results, -m: dump metadata (field = value), -a: all terms
        cmd = [self.recoll_cmd, "-c", config_path, "-n", str(limit), "-m", "-a"]

        # Add extra flags if configured (avoid duplicating -a or -m)
        if self.extra_flags:
            flags = [f for f in self.extra_flags.strip().split() if f not in ("-a", "-m")]
            cmd.extend(flags)

        cmd.append(formatted_query)

        env = {**os.environ, "XAPIAN_CJK_NGRAM": "1"}

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0, env=env)

            if result.returncode != 0:
                return [{"error": True, "profile": profile_name, "message": f"Recoll search failed: {result.stderr}"}]

            # Parse results
            results = []
            parsed_results = self._parse_recoll_output(result.stdout, profile_name, config_path)
            results.extend(parsed_results)

            return results

        except FileNotFoundError:
            return [{"error": True, "profile": profile_name, "message": "Recollq command not found. Please install recoll."}]
        except subprocess.TimeoutExpired:
            return [{"error": True, "profile": profile_name, "message": "Recoll search timed out"}]
        except Exception as e:
            return [{"error": True, "profile": profile_name, "message": f"Error: {str(e)}"}]

    def _finalize_recoll_record(self, current_result: dict[str, str], profile: str, config_path: str) -> dict[str, Any]:
        url = current_result.get("url", "")
        filename = current_result.get("filename", "")
        title = current_result.get("title", "")
        abstract = current_result.get("abstract", "")
        mimetype = current_result.get("mimetype") or current_result.get("mtype", "")

        # Resolve Annex shadow mirror paths back to real ~/annex/<rel_path>
        if "/annex-recoll/shadow/" in url and "X-Annex-Path:" in abstract:
            marker = "X-Annex-Path:"
            after = abstract.split(marker, 1)[1].strip()
            for stop_token in (" X-Annex-Status:", " X-Annex-Prev-Paths:", " X-Annex-Key:", "\n"):
                if stop_token in after:
                    after = after.split(stop_token, 1)[0].strip()
            if after:
                real_path = os.path.expanduser(os.path.join("~/annex", after))
                url = f"file://{real_path}"
                filename = os.path.basename(after)
                if not title:
                    title = after

        return {
            "error": False,
            "profile": profile,
            "config_path": config_path,
            "url": url,
            "filename": filename,
            "title": title,
            "author": current_result.get("author", ""),
            "mtime": current_result.get("mtime", ""),
            "fmtime": current_result.get("fmtime", ""),
            "mimetype": mimetype,
            "abstract": abstract,
        }

    def _parse_recoll_output(self, output: str, profile: str, config_path: str) -> list[dict[str, Any]]:
        """Parse recollq -m output (header line followed by field = value lines)."""
        results = []
        current_result: dict[str, str] = {}

        for raw_line in output.split("\n"):
            line = raw_line.strip()

            if not line:
                if current_result:
                    results.append(self._finalize_recoll_record(current_result, profile, config_path))
                    current_result = {}
                continue

            if "\t[" in raw_line and " = " not in line:
                if current_result:
                    results.append(self._finalize_recoll_record(current_result, profile, config_path))
                    current_result = {}
                parts = raw_line.split("\t")
                if len(parts) >= 2:
                    current_result["mtype"] = parts[0].strip()
                    raw_url = parts[1].strip()
                    if raw_url.startswith("[") and raw_url.endswith("]"):
                        current_result["url"] = raw_url[1:-1]
                if len(parts) >= 3:
                    raw_fn = parts[2].strip()
                    if raw_fn.startswith("[") and raw_fn.endswith("]"):
                        current_result["filename"] = raw_fn[1:-1]
                continue

            if " = " in line:
                field, value = line.split(" = ", 1)
                current_result[field.strip()] = value.strip()

        if current_result:
            results.append(self._finalize_recoll_record(current_result, profile, config_path))

        return results

    def _get_file_path(self, url: str) -> Optional[str]:
        """Extract file path from Recoll URL

        Args:
            url: Recoll URL (typically file:///path/to/file)

        Returns:
            File path or None if invalid
        """
        if url.startswith("file://"):
            return url[7:]  # Remove "file://" prefix
        return url

    async def open_path_action(self, ctx: Context, action_context: ActionContext) -> None:
        """Open the document file"""
        url = action_context.context_data.get("url", "")

        if not url:
            await self.api.notify(ctx, "Error: Missing file URL")
            return

        try:
            file_path = self._get_file_path(url)

            if not file_path or not os.path.exists(file_path):
                await self.api.notify(ctx, f"Error: File not found: {file_path}")
                return

            # Open with default application
            system = platform.system()
            if system == "Darwin":
                subprocess.Popen(["open", file_path])
            elif system == "Linux":
                subprocess.Popen(["xdg-open", file_path])
            elif system == "Windows":
                os.startfile(file_path)  # type: ignore[attr-defined]

        except Exception as e:
            await self.api.notify(ctx, f"Error opening file: {str(e)}")

    async def copy_path_action(self, ctx: Context, action_context: ActionContext) -> None:
        """Copy the file path to clipboard"""
        url = action_context.context_data.get("url", "")

        if not url:
            await self.api.notify(ctx, "Error: Missing file URL")
            return

        file_path = self._get_file_path(url)
        if not file_path:
            await self.api.notify(ctx, "Error: Invalid file URL")
            return

        system = platform.system()

        try:
            if system == "Darwin":  # macOS
                subprocess.run(["pbcopy"], input=file_path.encode(), check=True)
            elif system == "Linux":
                try:
                    subprocess.run(["xclip", "-selection", "clipboard"], input=file_path.encode(), check=True)
                except FileNotFoundError:
                    subprocess.run(["xsel", "--clipboard", "--input"], input=file_path.encode(), check=True)
            elif system == "Windows":
                subprocess.run(["clip"], input=file_path.encode(), check=True)

            await self.api.notify(ctx, "File path copied to clipboard")
        except Exception as e:
            await self.api.notify(ctx, f"Failed to copy file path: {str(e)}")

    async def query(self, ctx: Context, query: Query) -> List[Result]:
        results: List[Result] = []
        search_term = query.search.strip() if query.search else ""

        # Return empty results if search term is empty
        if not search_term:
            return results

        # Check if recollq is installed
        if not self.recoll_cmd:
            results.append(
                Result(
                    title="Recollq not found",
                    sub_title="Please set recoll-path in plugin settings or install recoll in PATH",
                    icon=WoxImage(
                        image_type=WoxImageType.RELATIVE,
                        image_data="image/app.png",
                    ),
                )
            )
            return results

        # Check if profiles are configured
        if not self.profiles:
            results.append(
                Result(
                    title="No profiles configured",
                    sub_title="Please configure recoll profiles in plugin settings",
                    icon=WoxImage(
                        image_type=WoxImageType.RELATIVE,
                        image_data="image/app.png",
                    ),
                )
            )
            return results

        # Calculate per-profile limit
        per_profile_limit = self.max_lines

        # Search in parallel for all profiles
        all_results = []

        with ThreadPoolExecutor(max_workers=len(self.profiles)) as executor:
            futures = {executor.submit(self._search_recoll, profile, search_term, per_profile_limit): profile for profile in self.profiles}

            for future in as_completed(futures):
                profile_results = future.result()
                all_results.extend(profile_results)

        # Process results
        for item in all_results[: self.max_lines]:
            if item.get("error"):
                results.append(
                    Result(
                        title=f"[{item['profile']}] Error",
                        sub_title=item["message"],
                        icon=WoxImage(
                            image_type=WoxImageType.RELATIVE,
                            image_data="image/app.png",
                        ),
                    )
                )
            else:
                # Format result
                profile = item["profile"]
                title_text = item["title"] or item["filename"] or "Untitled"
                author = item["author"]
                mtime = item["fmtime"] or item["mtime"]
                mimetype = item["mimetype"]
                abstract = item["abstract"]
                url = item["url"]

                title = f"[{profile}] {title_text}"

                subtitle_parts = []
                if author:
                    subtitle_parts.append(f"Author: {author}")
                if mtime:
                    subtitle_parts.append(f"Modified: {mtime}")
                if mimetype:
                    subtitle_parts.append(f"Type: {mimetype}")

                sub_title = " | ".join(subtitle_parts) if subtitle_parts else item["filename"]

                # Build actions
                action_context_data = {"url": url}
                actions = [
                    ResultAction(
                        name="Open file",
                        action=self.open_path_action,
                        is_default=True,
                        context_data=action_context_data,
                    ),
                    ResultAction(
                        name="Copy path",
                        action=self.copy_path_action,
                        context_data=action_context_data,
                    ),
                ]

                # Build preview properties
                preview_properties = {
                    "Profile": profile,
                    "File": self._get_file_path(url) or url,
                }
                if author:
                    preview_properties["Author"] = author
                if mtime:
                    preview_properties["Modified"] = mtime
                if mimetype:
                    preview_properties["MIME Type"] = mimetype

                # Create preview
                preview_data = abstract if abstract else f"File: {self._get_file_path(url) or url}"
                preview = WoxPreview(
                    preview_type=WoxPreviewType.TEXT,
                    preview_data=preview_data,
                    preview_properties=preview_properties,
                )

                # Create result
                result = Result(
                    title=title,
                    sub_title=sub_title,
                    icon=WoxImage(
                        image_type=WoxImageType.RELATIVE,
                        image_data="image/app.png",
                    ),
                    preview=preview,
                    actions=actions,
                )

                results.append(result)

        # If no results found
        if not results:
            results.append(
                Result(
                    title="No documents found",
                    sub_title=f"No results for query: {search_term}",
                    icon=WoxImage(
                        image_type=WoxImageType.RELATIVE,
                        image_data="image/app.png",
                    ),
                )
            )

        return results


plugin = RecollSearchPlugin()
