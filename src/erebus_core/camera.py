"""Camera / freecam access for one client (ErebusClient.camera).

Field offsets of the GameClient camera block come from the build profile (offline discovery, IT and US
signatures); the proven camera-switch shellcode of the client (`camera_freecam` / `camera_elastic`) performs the
actual switch, so the game's own set_camera() path is used and the elastic camera is always restorable.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass
class CameraPose:
    x: float
    y: float
    z: float
    pitch: float = 0.0
    roll: float = 0.0
    yaw: float = 0.0


def look_at(eye: tuple[float, float, float], target: tuple[float, float, float]) -> tuple[float, float]:
    """(pitch, yaw) in radians so a camera at `eye` faces `target` (Wizard101: z up, yaw around z)."""
    dx, dy, dz = (t - e for t, e in zip(target, eye))
    yaw = math.atan2(dy, dx)
    dist = math.hypot(dx, dy)
    pitch = -math.atan2(dz, dist) if dist or dz else 0.0
    return pitch, yaw


class CameraView:
    def __init__(self, client):
        self.client = client

    async def is_freecam(self) -> bool:
        try:
            return bool(await self.client.game_client.is_freecam())
        except Exception:
            return False

    async def controllers(self) -> dict:
        gc = self.client.game_client
        out = {}
        for name in ("elastic_camera_controller", "free_camera_controller", "selected_camera_controller"):
            try:
                ctl = await getattr(gc, name)()
                out[name] = await ctl.read_base_address() if ctl is not None else 0
            except Exception:
                out[name] = 0
        return out

    async def enable_freecam(self) -> None:
        if not await self.is_freecam():
            await self.client.camera_freecam()

    async def disable_freecam(self) -> None:
        """Back to the ElasticCamController (always safe to call)."""
        if await self.is_freecam():
            await self.client.camera_elastic()

    async def free_camera(self):
        return await self.client.game_client.free_camera_controller()

    async def pose(self) -> Optional[CameraPose]:
        cam = await self.free_camera() if await self.is_freecam() else await self.client.game_client.selected_camera_controller()
        if cam is None:
            return None
        pos = await cam.position()
        o = await cam.orientation()
        return CameraPose(pos.x, pos.y, pos.z, o.pitch, o.roll, o.yaw)

    async def set_pose(self, pose: CameraPose) -> None:
        """Move the freecam (enables it first)."""
        from .utils import XYZ, Orient
        await self.enable_freecam()
        cam = await self.free_camera()
        if cam is None:
            return
        await cam.write_position(XYZ(pose.x, pose.y, pose.z))
        await cam.write_orientation(Orient(pose.pitch, pose.roll, pose.yaw))

    async def look_at_point(self, eye, target) -> None:
        pitch, yaw = look_at(eye, target)
        await self.set_pose(CameraPose(*eye, pitch=pitch, roll=0.0, yaw=yaw))
