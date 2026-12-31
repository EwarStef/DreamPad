"""Encode an isolated, transactional cache-pinning request."""

import re
from collections.abc import Sequence


def encode_pin_frames(
    nonce: str, transfer: str, displayed: str, revision: int, keys: Sequence[str],
    routes: Sequence[tuple[str, str, str]] | None = None, *, source_key: str | None = None,
    extended_routes: bool = False,
) -> tuple[bytes, ...]:
    if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value)
           for value in (nonce, transfer, displayed)):
        raise ValueError("Invalid cache pin transaction token.")
    if type(revision) is not int or not 1 <= revision <= 0xFFFFFFFF:
        raise ValueError("Invalid cache pin revision.")
    if len(keys) > 12 or any(
        not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) for key in keys
    ) or len(set(keys)) != len(keys):
        raise ValueError("Invalid cache pin keys.")
    if routes is not None:
        if (not isinstance(source_key, str) or not re.fullmatch(r"[0-9a-f]{64}", source_key)
                or source_key not in keys or len(routes) > (37 if extended_routes else 5)):
            raise ValueError("Invalid navigation hint source or route count.")
        valid_actions = {"next", "previous", "home", "footer0", "footer1"}
        seen_actions = set()
        for route in routes:
            if not isinstance(route, tuple) or len(route) != 3:
                raise ValueError("Invalid navigation hint route.")
            action, context_revision, key = route
            extended_action = (
                extended_routes and isinstance(action, str)
                and re.fullmatch(r"(?:tile(?:[0-9]|1[0-9])|(?:page|prof)(?:0|[1-9][0-9]{0,3}))", action)
            )
            if (not isinstance(action, str) or (action not in valid_actions and not extended_action)
                    or action in seen_actions
                    or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
                    or key not in keys):
                raise ValueError("Invalid navigation hint route.")
            if action.startswith(("footer", "page", "prof")):
                if (not isinstance(context_revision, str)
                        or not re.fullmatch(r"[0-9a-f]{32}", context_revision)):
                    raise ValueError("Invalid navigation context revision.")
            elif context_revision != "-":
                raise ValueError("This navigation hint cannot have a context revision.")
            seen_actions.add(action)
    frames = [
        f"DREAMPAD/1 CACHE_PIN_BEGIN {nonce} {transfer} {displayed} {revision} {len(keys)}\n"
        if routes is None else
        f"DREAMPAD/1 CACHE_PIN_BEGIN {nonce} {transfer} {displayed} {revision} "
        f"{len(keys)} {len(routes)} {source_key}\n",
        *(
            f"DREAMPAD/1 CACHE_PIN_KEY {nonce} {transfer} {index} {key}\n"
            for index, key in enumerate(keys)
        ),
        *(
            f"DREAMPAD/1 CACHE_PIN_ROUTE {nonce} {transfer} {len(keys) + index} "
            f"{action} {context_revision} {key}\n"
            for index, (action, context_revision, key) in enumerate(routes or ())
        ),
        f"DREAMPAD/1 CACHE_PIN_COMMIT {nonce} {transfer} {revision}\n",
    ]
    return tuple(frame.encode("ascii") for frame in frames)
