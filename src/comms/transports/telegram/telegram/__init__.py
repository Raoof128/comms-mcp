"""Telegram read surface: the §35 service protocol and its backends.

Only ``telethon_adapter`` and its ``mtproto_admin``, ``mtproto_refusals`` and
``mtproto_views`` may import Telethon. Tool and dispatch import the protocol, never a backend (spec §37; design §6.1).
"""
