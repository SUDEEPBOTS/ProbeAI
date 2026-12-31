from __future__ import annotations

import importlib
import importlib.util
import logging
import pathlib
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CommandHandler = Callable[["CommandContext"], Awaitable[Any]]
CallbackHandler = Callable[["CallbackContext"], Awaitable[Any]]
MessageHook = Callable[["MessageContext"], Awaitable[bool]]


@dataclass
class CommandContext:
    router: Any
    message: dict
    chat_id: int
    chat_type: str
    user_id: int
    sender_chat_id: Optional[int]
    cmd: str
    args: List[str]
    raw_text: str
    is_group: bool
    is_staff: bool
    is_owner: bool
    thread_id: Optional[int]
    is_admin: bool = False

    async def reply(self, text: str, *, reply_markup: Optional[dict] = None, ttl: int = 0, rich: bool = False) -> Optional[dict]:
        reply_to = int(self.message.get("message_id") or 0) if self.is_group else None
        return await self.router._send_temp(
            self.chat_id,
            text,
            reply_markup=reply_markup,
            ttl=ttl,
            thread_id=self.thread_id,
            rich=rich,
            reply_to_message_id=reply_to,
        )

    @property
    def db(self) -> Any:
        return self.router.db

    @property
    def api(self) -> Any:
        return self.router.api

    @property
    def config(self) -> Any:
        return self.router.config


@dataclass
class CallbackContext:
    router: Any
    callback: dict
    cb_id: str
    data: str
    chat_id: int
    chat_type: str
    msg_id: int
    user_id: int
    is_group: bool
    is_staff: bool

    async def answer(self, text: Optional[str] = None, *, show_alert: bool = False) -> None:
        await self.router.api.answer_callback_query(self.cb_id, text, show_alert=show_alert)

    async def edit(self, rich_html: str, fallback_kb: Optional[dict] = None) -> None:
        await self.router._edit_card(self.chat_id, self.msg_id, rich_html, fallback_kb)

    @property
    def db(self) -> Any:
        return self.router.db

    @property
    def api(self) -> Any:
        return self.router.api


@dataclass
class MessageContext:
    router: Any
    message: dict
    chat_id: int
    chat_type: str
    is_edit: bool


@dataclass
class CommandMeta:
    name: str
    handler: CommandHandler
    description: str = ""
    group_only: bool = False
    admin_only: bool = False
    staff_only: bool = False
    owner_only: bool = False
    dm_only: bool = False
    plugin: str = ""


@dataclass
class PluginRegistry:
    commands: Dict[str, CommandMeta] = field(default_factory=dict)
    callbacks: List[Tuple[str, CallbackHandler, str]] = field(default_factory=list)
    message_hooks: List[Tuple[MessageHook, str]] = field(default_factory=list)
    loaded_plugins: List[str] = field(default_factory=list)
    failed_plugins: List[Tuple[str, str]] = field(default_factory=list)
    _current_plugin: str = ""

    def command(
        self,
        *names: str,
        description: str = "",
        group_only: bool = False,
        admin_only: bool = False,
        staff_only: bool = False,
        owner_only: bool = False,
        dm_only: bool = False,
    ) -> Callable[[CommandHandler], CommandHandler]:


        def decorator(fn: CommandHandler) -> CommandHandler:
            for nm in names:
                key = nm.strip().lower().lstrip("/")
                if not key:
                    continue
                self.commands[key] = CommandMeta(
                    name=key,
                    handler=fn,
                    description=description,
                    group_only=group_only,
                    admin_only=admin_only,
                    staff_only=staff_only,
                    owner_only=owner_only,
                    dm_only=dm_only,
                    plugin=self._current_plugin,
                )
            return fn

        return decorator

    def callback(self, prefix: str) -> Callable[[CallbackHandler], CallbackHandler]:


        def decorator(fn: CallbackHandler) -> CallbackHandler:
            self.callbacks.append((prefix, fn, self._current_plugin))
            return fn

        return decorator

    def message_hook(self, fn: MessageHook) -> MessageHook:

        self.message_hooks.append((fn, self._current_plugin))
        return fn

    def find_callback(self, data: str) -> Optional[CallbackHandler]:
        for prefix, fn, _ in self.callbacks:
            if data.startswith(prefix):
                return fn
        return None

    def load_package_plugins(self, package_name: str = "probeai.plugins") -> List[str]:

        pkg = importlib.import_module(package_name)
        pkg_path = pathlib.Path(pkg.__file__).resolve().parent
        files = sorted(pkg_path.rglob("*.py"))
        for fp in files:
            rel = fp.relative_to(pkg_path)
            if any(part.startswith("_") for part in rel.parts):
                continue
            mod_name = package_name + "." + ".".join(rel.with_suffix("").parts)
            self._load_module_name(mod_name)
        logger.info(
            "Auto-loaded %d plugin(s) (%d command(s), %d callback(s), %d failed)",
            len(self.loaded_plugins),
            len(self.commands),
            len(self.callbacks),
            len(self.failed_plugins),
        )
        return list(self.loaded_plugins)

    def load_directory(self, directory: str | pathlib.Path) -> List[str]:

        base = pathlib.Path(directory).resolve()
        if not base.is_dir():
            return []
        for fp in sorted(base.rglob("*.py")):
            rel = fp.relative_to(base)
            if any(part.startswith("_") for part in rel.parts):
                continue
            mod_name = f"custom_plugin_{'_'.join(rel.with_suffix('').parts)}"
            self._load_file(mod_name, fp)
        return list(self.loaded_plugins)

    def _load_module_name(self, mod_name: str) -> None:
        self._current_plugin = mod_name
        try:
            mod = importlib.import_module(mod_name)
            setup_fn = getattr(mod, "setup", None)
            if callable(setup_fn):
                setup_fn(self)
                self.loaded_plugins.append(mod_name)
        except Exception as exc:
            self.failed_plugins.append((mod_name, f"{type(exc).__name__}: {exc}"))
            logger.exception("Failed to load plugin %s", mod_name)
        finally:
            self._current_plugin = ""

    def _load_file(self, mod_name: str, file_path: pathlib.Path) -> None:
        self._current_plugin = str(file_path.name)
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
            if spec is None or spec.loader is None:
                return
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            setup_fn = getattr(mod, "setup", None)
            if callable(setup_fn):
                setup_fn(self)
                self.loaded_plugins.append(str(file_path.name))
        except Exception as exc:
            self.failed_plugins.append((str(file_path.name), f"{type(exc).__name__}: {exc}"))
            logger.exception("Failed to load custom plugin %s", file_path)
        finally:
            self._current_plugin = ""
