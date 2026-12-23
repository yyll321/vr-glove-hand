"""Shenhao five-channel UDP transport for the local arm simulator."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
import logging
import math
import socket
import struct


ARM_ID = 5
JOINT_COUNT = 5
COMMAND_PORT = 14550
FEEDBACK_PORT = 14551
DISCOVERY_PORT = 14552
FEEDBACK_RATE = 30.0
COMMAND_HEADER = struct.Struct("<ii")
COMMAND_TARGETS = {
    1: struct.Struct("<5f"),
    2: struct.Struct("<5f"),
    4: struct.Struct("<4f"),
}
FEEDBACK_PACKET = struct.Struct("<i5f5fif")
DISCOVERY_PACKET = struct.Struct("<4sBBiHH20s")
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Command:
    mode: int
    values: tuple[float, ...]


def pack_command(mode, values):
    """Encode a command for a panel or test client using the original arm protocol."""
    target_format = COMMAND_TARGETS.get(mode)
    if target_format is None:
        raise ValueError(f"unsupported five-function arm mode {mode}")
    if len(values) != target_format.size // 4:
        raise ValueError(f"wrong number of values for mode {mode}")
    return COMMAND_HEADER.pack(ARM_ID, mode) + target_format.pack(*values)


def decode_command(packet) -> Command | None:
    """Decode the five-function arm's command frame, with exact length checks."""
    if len(packet) < COMMAND_HEADER.size:
        return None
    arm, mode = COMMAND_HEADER.unpack_from(packet)
    target_format = COMMAND_TARGETS.get(mode)
    if arm != ARM_ID or target_format is None:
        return None
    if len(packet) != COMMAND_HEADER.size + target_format.size:
        return None
    return Command(mode, target_format.unpack_from(packet, COMMAND_HEADER.size))


def _joint_fields(values):
    fields = tuple(values[:JOINT_COUNT])
    return fields + (0.0,) * (JOINT_COUNT - len(fields))


def pack_feedback(position, effort, *, gripper_status=0, gripper_force=0.0):
    """Pack joint positions in degrees and effort slots as motor current in milliamperes."""
    return FEEDBACK_PACKET.pack(
        ARM_ID, *_joint_fields(position), *_joint_fields(effort), gripper_status, gripper_force
    )


def pack_discovery(name, command_port, feedback_port):
    name = (name or "").strip() or socket.gethostname() or "remote_communicator"
    name = "".join(char for char in name if char.isalnum() or char in "._-")
    if not name:
        raise ValueError("discovery name has no usable characters")
    wire_name = name[:20].encode("ascii", "ignore")
    return DISCOVERY_PACKET.pack(b"RCD1", 1, 1, ARM_ID, command_port, feedback_port, wire_name)


class UdpBridge:
    """Receive and publish arm frames using a monotonic clock owned by the caller."""

    def __init__(
        self,
        bind_host="127.0.0.1",
        command_port=COMMAND_PORT,
        feedback_port=FEEDBACK_PORT,
        feedback_mode="auto",
        feedback_host=None,
        broadcast_address=None,
        discovery_enabled=True,
        discovery_port=DISCOVERY_PORT,
        discovery_name=None,
        discovery_interval=1.0,
        peer_timeout=3.0,
        feedback_rate=FEEDBACK_RATE,
        feedback_reconnect_interval=5.0,
    ):
        bind_ip = IPv4Address(bind_host)
        fallback_address = str(bind_ip) if bind_ip.is_loopback else "255.255.255.255"
        self.broadcast_address = str(IPv4Address(broadcast_address or fallback_address))
        self.feedback_mode = feedback_mode.strip().lower()
        if self.feedback_mode not in {"auto", "broadcast", "fixed"}:
            raise ValueError("feedback mode must be auto, broadcast or fixed")
        if self.feedback_mode == "fixed" and not feedback_host:
            raise ValueError("fixed feedback requires a feedback host")
        self.feedback_host = str(IPv4Address(feedback_host)) if feedback_host else None
        for port in (command_port, feedback_port, discovery_port):
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError("UDP ports must be integers from 1 to 65535")
        for interval in (discovery_interval, peer_timeout, feedback_rate, feedback_reconnect_interval):
            if not math.isfinite(interval) or interval <= 0:
                raise ValueError("UDP rates and intervals must be positive and finite")

        self.command_port = command_port
        self.feedback_port = feedback_port
        self.discovery_port = discovery_port
        self.bind_host = str(bind_ip)
        self._discovery_packet = (
            pack_discovery(discovery_name, command_port, feedback_port) if discovery_enabled else None
        )
        self._discovery_interval = discovery_interval
        self._peer_timeout = peer_timeout
        self._feedback_interval = 1.0 / feedback_rate
        self._feedback_reconnect_interval = feedback_reconnect_interval
        self._peer = None
        self._next_feedback = None
        self._next_discovery = None
        self._next_reconnect = None
        self._listener = None
        self._feedback = None
        self._discovery = None

        try:
            self._listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self._listener.bind((self.bind_host, command_port))
            self._listener.setblocking(False)
            self._feedback = self._outbound_socket()
            if discovery_enabled:
                self._discovery = self._outbound_socket()
        except OSError:
            self.close()
            raise

    @staticmethod
    def _outbound_socket():
        udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            udp_socket.setblocking(False)
        except OSError:
            udp_socket.close()
            raise
        return udp_socket

    def poll(self, now: float) -> list[Command]:
        commands = []
        # Bound the work per update when a client continuously fills the receive queue.
        for _ in range(256):
            try:
                packet, source = self._listener.recvfrom(65535)
            except BlockingIOError:
                break
            command = decode_command(packet)
            if command is None:
                continue
            self._peer = (source[0], now)
            # The hardware protocol can represent NaN and infinity. Keep them out of the plant.
            if all(math.isfinite(value) for value in command.values):
                commands.append(command)
        return commands

    def _feedback_destination(self, now):
        if self.feedback_mode == "fixed":
            return self.feedback_host, self.feedback_port
        if self.feedback_mode == "auto" and self._peer is not None:
            host, last_seen = self._peer
            if now - last_seen <= self._peer_timeout:
                return host, self.feedback_port
        return self.broadcast_address, self.feedback_port

    def publish(self, position, effort, now: float, *, tactile_status=0, tactile_force=0.0):
        discovery_due = self._next_discovery is None or now >= self._next_discovery
        if self._discovery is not None and discovery_due:
            self._next_discovery = now + self._discovery_interval
            try:
                self._discovery.sendto(
                    self._discovery_packet, (self.broadcast_address, self.discovery_port)
                )
            except OSError as error:
                LOGGER.warning("Cannot broadcast discovery: %s", error)

        if self._next_feedback is not None and now < self._next_feedback:
            return
        scheduled_time = now if self._next_feedback is None else self._next_feedback
        periods_elapsed = math.floor((now - scheduled_time) / self._feedback_interval)
        self._next_feedback = scheduled_time + (periods_elapsed + 1) * self._feedback_interval

        if self._feedback is None:
            if now < self._next_reconnect:
                return
            try:
                self._feedback = self._outbound_socket()
            except OSError as error:
                self._next_reconnect = now + self._feedback_reconnect_interval
                LOGGER.warning("Cannot recreate feedback socket: %s", error)
                return

        packet = pack_feedback(
            position, effort, gripper_status=tactile_status, gripper_force=tactile_force
        )
        try:
            self._feedback.sendto(packet, self._feedback_destination(now))
        except OSError as error:
            LOGGER.warning("Cannot send feedback: %s", error)
            self._feedback.close()
            self._feedback = None
            self._next_reconnect = now + self._feedback_reconnect_interval

    def close(self):
        for attribute in ("_listener", "_feedback", "_discovery"):
            udp_socket = getattr(self, attribute)
            if udp_socket is not None:
                udp_socket.close()
                setattr(self, attribute, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
