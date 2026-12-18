"""Erebus native engine (zero wizwalker at runtime).

Native layer (stdlib + ctypes only): win32, process, scanner, rtti, build_profile, discovery, hooks.
Domain layer (ported and maintained here, originally derived from WizWalker / WizSprinter, GPL-3.0):
memory objects, combat, file readers, scripting, sprinter (navigator / combat configs), client.
"""
from loguru import logger

from .constants import *
from .errors import *
from .utils import XYZ, Orient, Rectangle
from . import combat, memory, utils
from .file_readers import CacheHandler, NifMap, Wad
from .mouse_handler import MouseHandler
from .client import Client, ErebusClient
from .client_handler import ClientHandler
from .hotkey import *

logger.disable("src.erebus_core")
logger.enable("src.erebus_core.memory.handler")   # hook/unhook/state-file events must stay visible
logger.enable("src.erebus_core.hooks")

from .process import Process, MemoryView, BufferMemory, Vec3, is_user_ptr, InvalidPointer
from .build_profile import BuildProfile
from .hooks import HookManager
