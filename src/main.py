import gzip
import json
import os
import platform
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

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
        self.max_lines = 40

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
                return os.path.realpath(expanded_path)

        # On macOS, prefer the real app bundle binary before PATH symlinks so Recoll finds Resources/
        if platform.system() == "Darwin":
            mac_bin = f"/Applications/Recoll.app/Contents/MacOS/{command_name}"
            if os.path.isfile(mac_bin) and os.access(mac_bin, os.X_OK):
                return mac_bin

        found = shutil.which(command_name)
        if found:
            return os.path.realpath(found)

        for candidate in (
            f"/Applications/Recoll.app/Contents/MacOS/{command_name}",
            f"/home/linuxbrew/.linuxbrew/bin/{command_name}",
            f"/opt/homebrew/bin/{command_name}",
            f"/usr/bin/{command_name}",
            os.path.expanduser(f"~/.local/bin/{command_name}"),
        ):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return os.path.realpath(candidate)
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
            parsed_results = self._parse_recoll_output(result.stdout, profile_name, config_path, query=query)
            results.extend(parsed_results)

            return results

        except FileNotFoundError:
            return [{"error": True, "profile": profile_name, "message": "Recollq command not found. Please install recoll."}]
        except subprocess.TimeoutExpired:
            return [{"error": True, "profile": profile_name, "message": "Recoll search timed out"}]
        except Exception as e:
            return [{"error": True, "profile": profile_name, "message": f"Error: {str(e)}"}]

    def _read_annex_shadow(self, shadow_path: Optional[str], max_bytes: int = 65536) -> dict[str, str]:
        """Read untruncated X-Annex-* headers and extracted body text from a shadow .txt(.gz) file."""
        if not shadow_path or not os.path.isfile(shadow_path):
            return {}
        try:
            if shadow_path.endswith(".gz"):
                with gzip.open(shadow_path, "rt", encoding="utf-8", errors="replace") as f:
                    raw = f.read(max_bytes)
            else:
                with open(shadow_path, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read(max_bytes)
        except Exception:
            return {}

        headers: dict[str, str] = {}
        lines = raw.splitlines()
        body_start = 0
        for idx, line in enumerate(lines):
            if not line.strip():
                body_start = idx + 1
                break
            if ":" in line and line.startswith("X-Annex-"):
                key, _, value = line.partition(":")
                headers[key.strip()] = value.strip()
                body_start = idx + 1
            else:
                body_start = idx
                break

        body = "\n".join(lines[body_start:]).strip()
        return {
            "key": headers.get("X-Annex-Key", ""),
            "path": headers.get("X-Annex-Path", ""),
            "status": headers.get("X-Annex-Status", ""),
            "body": body,
        }

    def _build_snippet(self, text: str, query: str, max_len: int = 4000) -> str:
        """Build a readable preview snippet centered around the first matching query term."""
        cleaned = re.sub(r"[ \t]+", " ", text)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        if not cleaned or len(cleaned) <= max_len:
            return cleaned

        terms = [t for t in re.split(r"\s+", query.strip()) if len(t) >= 2 and not t.startswith("-")]
        lower_text = cleaned.lower()
        match_pos = -1
        for term in terms:
            pos = lower_text.find(term.lower())
            if pos != -1:
                match_pos = pos
                break

        if match_pos == -1 or match_pos < max_len // 3:
            return cleaned[:max_len].rstrip() + "…"

        start = max(0, match_pos - max_len // 4)
        end = min(len(cleaned), start + max_len)
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(cleaned) else ""
        return f"{prefix}{cleaned[start:end].strip()}{suffix}"

    def _strip_annex_headers_from_abstract(self, abstract: str) -> str:
        """Remove X-Annex-* header metadata from a fallback recoll abstract string."""
        if "X-Annex-" not in abstract:
            return abstract
        cleaned = re.sub(r"X-Annex-(?:Key|Path|Status|Tokens|Prev-Paths):[^\n]*", "", abstract)
        cleaned = re.sub(r"\s+X-Annex\b.*$", "", cleaned)
        return cleaned.strip()

    _TEXT_FALLBACK_EXTS = frozenset(
        {
            ".txt",
            ".md",
            ".org",
            ".json",
            ".yaml",
            ".yml",
            ".toml",
            ".csv",
            ".log",
            ".py",
            ".rb",
            ".sh",
            ".el",
            ".js",
            ".ts",
            ".html",
            ".xml",
            ".svg",
            ".sql",
            ".tex",
            ".rst",
        }
    )
    _IMAGE_PREVIEW_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
    _AUDIO_PREVIEW_EXTS = frozenset({".mp3", ".flac", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".aiff", ".aif"})
    _NOISE_PATH_MARKERS = (
        "/.config/",
        "/.gemini/",
        "/.claude/",
        "/.codex/",
        "/.cache/",
        "/.local/share/",
        "/.local/state/",
    )
    _NOISE_FILENAMES = frozenset({"history", "saveplace", ".emacs.desktop", "recentf.eld"})

    def _extract_audio_metadata(self, file_path: str) -> dict[str, str]:
        """Extract audio duration, codec, bitrate, sample rate, and tags via ffprobe or afinfo."""
        meta: dict[str, str] = {}
        try:
            size_bytes = os.path.getsize(file_path)
            if size_bytes >= 1024 * 1024:
                meta["size"] = f"{size_bytes / (1024 * 1024):.2f} MB"
            else:
                meta["size"] = f"{size_bytes / 1024:.1f} KB"
        except Exception:
            pass

        ffprobe = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
        if ffprobe and os.path.isfile(ffprobe):
            try:
                res = subprocess.run(
                    [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", file_path],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
                if res.returncode == 0 and res.stdout.strip():
                    info = json.loads(res.stdout)
                    fmt = info.get("format") or {}
                    tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
                    if tags.get("title"):
                        meta["title"] = tags["title"]
                    if tags.get("artist"):
                        meta["artist"] = tags["artist"]
                    if tags.get("album"):
                        meta["album"] = tags["album"]
                    if fmt.get("duration"):
                        secs = int(float(fmt["duration"]))
                        meta["duration"] = f"{secs // 60}:{secs % 60:02d}"
                    if fmt.get("bit_rate"):
                        meta["bitrate"] = f"{int(fmt['bit_rate']) // 1000} kbps"
                    for st in info.get("streams") or []:
                        if st.get("codec_type") == "audio":
                            if st.get("codec_name"):
                                meta["codec"] = str(st["codec_name"]).upper()
                            if st.get("sample_rate"):
                                sr = int(st["sample_rate"])
                                meta["sample_rate"] = f"{sr / 1000:.1f} kHz"
                            if st.get("channels"):
                                ch = int(st["channels"])
                                meta["channels"] = "Stereo" if ch == 2 else ("Mono" if ch == 1 else f"{ch}ch")
                            break
                    return meta
            except Exception:
                pass

        if platform.system() == "Darwin" and shutil.which("afinfo"):
            try:
                res = subprocess.run(["afinfo", file_path], capture_output=True, text=True, timeout=2.0)
                if res.returncode == 0:
                    m_dur = re.search(r"estimated duration:\s*([0-9.]+)", res.stdout)
                    if m_dur:
                        secs = int(float(m_dur.group(1)))
                        meta["duration"] = f"{secs // 60}:{secs % 60:02d}"
                    m_br = re.search(r"bit rate:\s*(\d+)", res.stdout)
                    if m_br:
                        meta["bitrate"] = f"{int(m_br.group(1)) // 1000} kbps"
            except Exception:
                pass
        return meta

    async def preview_audio_action(self, ctx: Context, action_context: ActionContext) -> None:
        """Quick Look / instant preview for audio files."""
        url = action_context.context_data.get("url", "")
        file_path = self._get_file_path(url)
        if not file_path:
            return
        file_path = await self._ensure_annex_present(ctx, file_path)
        if not file_path:
            return
        system = platform.system()
        try:
            if system == "Darwin" and shutil.which("qlmanage"):
                subprocess.Popen(["qlmanage", "-p", file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("ffplay"):
                subprocess.Popen(["ffplay", "-nodisp", "-autoexit", file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif system == "Darwin":
                subprocess.Popen(["open", file_path])
            else:
                subprocess.Popen(["xdg-open", file_path])
        except Exception as e:
            await self.api.notify(ctx, f"Failed to preview audio: {str(e)}")

    def _compute_result_score(self, item: dict[str, Any], query: str) -> float:
        if item.get("error"):
            return 0.0
        base = float(item.get("relevancy", 0.0))
        if base <= 0.0:
            base = max(10.0, 80.0 - int(item.get("rank_index", 0)) * 2.0)

        url = str(item.get("url", ""))
        resolved = self._get_file_path(url) or url
        fname = os.path.basename(resolved).lower()
        title_l = str(item.get("title", "")).lower()
        terms = [t.lower() for t in re.split(r"\s+", query.strip()) if len(t) >= 2 and not t.startswith("-")]
        if terms and all(t in fname or t in title_l for t in terms):
            base += 25.0
        elif terms and any(t in fname or t in title_l for t in terms):
            base += 10.0

        if item.get("abstract"):
            base += 8.0

        if any(m in resolved for m in self._NOISE_PATH_MARKERS) or fname in self._NOISE_FILENAMES or fname.endswith(".eld"):
            base -= 60.0

        return round(max(1.0, base), 2)

    def _read_local_text_fallback(self, file_path: str, max_bytes: int = 65536) -> str:
        """Read local plain-text file content when shadow index was metadata-only."""
        if not file_path or not os.path.isfile(file_path):
            return ""
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in self._TEXT_FALLBACK_EXTS:
            return ""
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read(max_bytes).strip()
        except Exception:
            return ""

    def _parse_relevancy(self, raw_rating: str) -> float:
        """Parse Recoll relevancyrating (e.g. '100%', '84.5%') to float."""
        if not raw_rating:
            return 0.0
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", raw_rating)
        return float(m.group(1)) if m else 0.0

    def _parse_mtime_int(self, raw_mtime: str) -> int:
        """Parse Recoll mtime/fmtime numeric timestamp string to int."""
        if not raw_mtime:
            return 0
        try:
            return int(raw_mtime.strip())
        except ValueError:
            return 0

    def _finalize_recoll_record(
        self,
        current_result: dict[str, str],
        profile: str,
        config_path: str,
        query: str = "",
        rank_index: int = 0,
    ) -> dict[str, Any]:
        url = current_result.get("url", "")
        filename = current_result.get("filename", "")
        title = current_result.get("title", "")
        abstract = current_result.get("abstract", "")
        mimetype = current_result.get("mimetype") or current_result.get("mtype", "")
        relevancy = self._parse_relevancy(current_result.get("relevancyrating", ""))
        mtime_raw = current_result.get("fmtime") or current_result.get("mtime", "")
        mtime_int = self._parse_mtime_int(mtime_raw)
        annex_rel_path = ""
        annex_archived = False
        real_path = ""

        # Resolve Annex shadow mirror paths back to real ~/annex/<rel_path>
        if "/annex-recoll/shadow/" in url:
            shadow_path = self._get_file_path(url)
            shadow = self._read_annex_shadow(shadow_path)
            rel_path = shadow.get("path", "")

            if not rel_path and "X-Annex-Path:" in abstract:
                after = abstract.split("X-Annex-Path:", 1)[1].strip()
                rel_path = re.split(r"\s+X-Annex(?:-|\b)|\n", after, maxsplit=1)[0].strip()

            if rel_path:
                annex_root = os.path.expanduser(os.environ.get("ANNEX_ROOT", "~/annex"))
                real_path = os.path.join(annex_root, rel_path)
                url = f"file://{real_path}"
                filename = os.path.basename(rel_path)
                title = filename
                annex_rel_path = rel_path
                annex_archived = os.path.lexists(real_path) and not os.path.exists(real_path)

            body = shadow.get("body", "")
            if not body and real_path and os.path.isfile(real_path):
                body = self._read_local_text_fallback(real_path)

            if body:
                abstract = self._build_snippet(body, query)
            else:
                abstract = self._strip_annex_headers_from_abstract(abstract)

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
            "mtime_int": mtime_int,
            "relevancy": relevancy,
            "rank_index": rank_index,
            "mimetype": mimetype,
            "abstract": abstract,
            "annex_rel_path": annex_rel_path,
            "annex_archived": annex_archived,
        }

    def _parse_recoll_output(
        self,
        output: str,
        profile: str,
        config_path: str,
        query: str = "",
    ) -> list[dict[str, Any]]:
        """Parse recollq -m output (header line followed by field = value lines)."""
        results = []
        current_result: dict[str, str] = {}

        for raw_line in output.split("\n"):
            line = raw_line.strip()

            if not line:
                if current_result:
                    results.append(self._finalize_recoll_record(current_result, profile, config_path, query, len(results)))
                    current_result = {}
                continue

            if "\t[" in raw_line and " = " not in line:
                if current_result:
                    results.append(self._finalize_recoll_record(current_result, profile, config_path, query, len(results)))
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
            results.append(self._finalize_recoll_record(current_result, profile, config_path, query, len(results)))

        return results

    def _format_display_title(self, title: str, filename: str, file_path: str) -> str:
        """Ensure Wox title always surfaces the actual filename instead of a long full path."""
        clean_filename = os.path.basename(filename) if filename else ""
        if not clean_filename and file_path:
            clean_filename = os.path.basename(file_path)

        clean_title = (title or "").strip()
        if clean_title.startswith("file://") or "/" in clean_title or "\\" in clean_title:
            clean_title = os.path.basename(unquote(clean_title))

        if not clean_title or clean_title.startswith("SHA256E-"):
            return clean_filename or "Untitled"

        if clean_filename and clean_title != clean_filename and not clean_filename.startswith("SHA256E-"):
            if clean_filename.lower().startswith(clean_title.lower()):
                return clean_filename
            return f"{clean_filename} — {clean_title}"

        return clean_title

    def _compact_dir(self, dir_path: str, max_len: int = 56) -> str:
        """Compact long directory paths so subtitle metadata remains visible in Wox."""
        if not dir_path or len(dir_path) <= max_len:
            return dir_path
        parts = [p for p in dir_path.split("/") if p]
        if len(parts) >= 3:
            compact = f"{parts[0]}/…/{parts[-1]}"
            if len(compact) <= max_len:
                return compact
        head = max_len // 3
        tail = max_len - head - 1
        return f"{dir_path[:head]}…{dir_path[-tail:]}"

    def _get_file_path(self, url: str) -> Optional[str]:
        """Extract percent-decoded local file path from Recoll URL."""
        if url.startswith("file://"):
            return unquote(url[7:])
        return unquote(url)

    def _fetch_archived_annex_file(self, file_path: str) -> bool:
        """Fetch an archived git-annex symlink target on demand."""
        annex_root = os.path.realpath(os.path.expanduser(os.environ.get("ANNEX_ROOT", "~/annex")))
        parent_real = os.path.realpath(os.path.dirname(file_path))
        if not (parent_real == annex_root or parent_real.startswith(annex_root + os.sep)):
            return False
        rel_path = os.path.relpath(os.path.join(parent_real, os.path.basename(file_path)), annex_root)
        try:
            res = subprocess.run(
                ["git", "-C", annex_root, "annex", "get", "--", rel_path],
                capture_output=True,
                text=True,
                timeout=120,
            )
            return res.returncode == 0 and os.path.exists(file_path)
        except Exception:
            return False

    async def open_path_action(self, ctx: Context, action_context: ActionContext) -> None:
        """Open the document file (auto-fetching archived git-annex symlinks)."""
        url = action_context.context_data.get("url", "")

        if not url:
            await self.api.notify(ctx, "Error: Missing file URL")
            return

        try:
            file_path = self._get_file_path(url)

            if not file_path:
                await self.api.notify(ctx, f"Error: File not found: {file_path}")
                return

            if not os.path.exists(file_path):
                if os.path.lexists(file_path):
                    await self.api.notify(ctx, f"Fetching from git-annex: {os.path.basename(file_path)}...")
                    if not self._fetch_archived_annex_file(file_path):
                        await self.api.notify(ctx, f"Error: Could not fetch archived annex file: {file_path}")
                        return
                else:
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

    async def open_folder_action(self, ctx: Context, action_context: ActionContext) -> None:
        """Reveal the file or open its containing folder."""
        url = action_context.context_data.get("url", "")
        if not url:
            await self.api.notify(ctx, "Error: Missing file URL")
            return

        try:
            file_path = self._get_file_path(url)
            folder = os.path.dirname(file_path) if file_path else ""
            if not folder or not os.path.isdir(folder):
                await self.api.notify(ctx, f"Error: Folder not found: {folder}")
                return

            system = platform.system()
            if system == "Darwin":
                if file_path and os.path.lexists(file_path):
                    subprocess.Popen(["open", "-R", file_path])
                else:
                    subprocess.Popen(["open", folder])
            elif system == "Linux":
                subprocess.Popen(["xdg-open", folder])
            elif system == "Windows":
                os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as e:
            await self.api.notify(ctx, f"Error opening folder: {str(e)}")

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

        # Search in parallel for all profiles, then rank globally by relevance (highest rank first)
        per_profile_limit = self.max_lines
        all_results: list[dict[str, Any]] = []

        with ThreadPoolExecutor(max_workers=len(self.profiles)) as executor:
            futures = {
                executor.submit(self._search_recoll, profile, search_term, per_profile_limit): profile
                for profile in self.profiles
            }

            for future in as_completed(futures):
                all_results.extend(future.result())

        for item in all_results:
            item["computed_score"] = self._compute_result_score(item, search_term)

        all_results.sort(
            key=lambda item: (
                1 if item.get("error") else 0,
                -float(item.get("computed_score", 0.0)),
                -float(item.get("relevancy", 0.0)),
                0 if item.get("abstract") else 1,
                -int(item.get("mtime_int", 0)),
                int(item.get("rank_index", 0)),
            )
        )

        # Process results
        for rank_idx, item in enumerate(all_results[: self.max_lines]):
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
                author = item["author"]
                mtime = item["fmtime"] or item["mtime"]
                mimetype = item["mimetype"]
                abstract = item["abstract"]
                url = item["url"]
                resolved_path = self._get_file_path(url) or url
                title_text = self._format_display_title(item["title"], item["filename"], resolved_path)

                title = f"[{profile}] {title_text}"

                annex_rel_path = item.get("annex_rel_path", "")
                annex_archived = bool(item.get("annex_archived", False))

                subtitle_parts = []
                if annex_rel_path:
                    rel_dir = self._compact_dir(os.path.dirname(annex_rel_path))
                    if rel_dir:
                        subtitle_parts.append(rel_dir)
                    if annex_archived:
                        subtitle_parts.append("[Archived]")
                else:
                    parent_dir = self._compact_dir(os.path.dirname(resolved_path).replace(os.path.expanduser("~"), "~", 1))
                    if parent_dir:
                        subtitle_parts.append(parent_dir)
                if author:
                    subtitle_parts.append(f"Author: {author}")
                if mtime:
                    subtitle_parts.append(f"Modified: {mtime}")
                if mimetype and not annex_rel_path:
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
                    ResultAction(
                        name="Reveal in folder",
                        action=self.open_folder_action,
                        context_data=action_context_data,
                    ),
                ]

                # Build preview properties
                preview_properties = {
                    "Profile": profile,
                    "File": annex_rel_path or resolved_path,
                }
                if annex_rel_path:
                    preview_properties["Storage"] = "Archived (git annex get on open)" if annex_archived else "Local"
                if author:
                    preview_properties["Author"] = author
                if mtime:
                    preview_properties["Modified"] = mtime
                if mimetype and not annex_rel_path:
                    preview_properties["MIME Type"] = mimetype

                # Create preview (image preview, audio metadata card, or clean text body)
                ext = os.path.splitext(resolved_path)[1].lower()
                if ext in self._IMAGE_PREVIEW_EXTS and os.path.isfile(resolved_path):
                    if abstract:
                        preview_properties["OCR"] = abstract[:300]
                    preview = WoxPreview(
                        preview_type=WoxPreviewType.IMAGE,
                        preview_data=f"absolute:{resolved_path}",
                        preview_properties=preview_properties,
                    )
                elif ext in self._AUDIO_PREVIEW_EXTS and os.path.isfile(resolved_path):
                    ameta = self._extract_audio_metadata(resolved_path)
                    actions.insert(
                        1,
                        ResultAction(
                            name="Preview audio (Quick Look)",
                            action=self.preview_audio_action,
                            context_data=action_context_data,
                        ),
                    )
                    if ameta.get("duration"):
                        preview_properties["Duration"] = ameta["duration"]
                    if ameta.get("codec"):
                        preview_properties["Codec"] = ameta["codec"]
                    if ameta.get("bitrate"):
                        preview_properties["Bitrate"] = ameta["bitrate"]
                    if ameta.get("sample_rate"):
                        preview_properties["Sample Rate"] = ameta["sample_rate"]
                    md_lines = [f"### 🎵 {ameta.get('title') or title_text}"]
                    if ameta.get("artist") or ameta.get("album"):
                        md_lines.append(f"- **Artist / Album**: {ameta.get('artist', '-')} / {ameta.get('album', '-')}")
                    spec_parts = [p for p in [ameta.get("duration"), ameta.get("codec"), ameta.get("sample_rate"), ameta.get("bitrate"), ameta.get("channels"), ameta.get("size")] if p]
                    if spec_parts:
                        md_lines.append(f"- **Audio**: {' · '.join(spec_parts)}")
                    md_lines.append(f"- **Path**: `{annex_rel_path or resolved_path}`")
                    if abstract:
                        md_lines.extend(["", "---", "", abstract])
                    preview = WoxPreview(
                        preview_type=WoxPreviewType.MARKDOWN,
                        preview_data="\n".join(md_lines),
                        preview_properties=preview_properties,
                    )
                else:
                    if annex_rel_path:
                        header = f"Path: {annex_rel_path}\n"
                        if abstract:
                            preview_data = f"{header}\n{abstract}"
                        elif annex_archived:
                            preview_data = f"{header}\n(아카이브된 파일 — Enter로 열면 git annex get으로 가져옵니다)"
                        elif os.path.isfile(resolved_path):
                            size_kb = os.path.getsize(resolved_path) / 1024.0
                            preview_data = f"{header}\n(바이너리/텍스트 미추출 파일, {size_kb:.1f} KB — Enter로 열기)"
                        else:
                            preview_data = f"{header}\n(경로/파일명 인덱스)"
                    else:
                        preview_data = abstract if abstract else f"File: {resolved_path}"
                    preview = WoxPreview(
                        preview_type=WoxPreviewType.TEXT,
                        preview_data=preview_data,
                        preview_properties=preview_properties,
                    )

                # Create result with explicit relevancy score so Wox preserves rank order
                result_score = max(1.0, float(item.get("computed_score", 0.0)) * 10.0 - rank_idx * 0.1)
                result = Result(
                    title=title,
                    sub_title=sub_title,
                    score=result_score,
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
