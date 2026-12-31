"""Button label templates; actions must be configured separately."""

from uuid import uuid4

from .profiles import Button


PRESETS: dict[str, tuple[str, ...]] = {
    "FreeCAD": (
        "Front", "Back", "Left", "Right", "Top", "Bottom", "Isometric",
        "Fit View", "Section View", "Random Color",
        "Line", "Polyline", "Circle", "Arc", "Rectangle", "Trim", "Extend",
        "Coincident", "Parallel", "Perpendicular", "Horizontal", "Vertical",
        "Equal", "Distance", "Radius", "Pad", "Pocket", "Fillet", "Chamfer",
        "Mirror", "Polar Pattern", "Linear Pattern", "Datum Plane", "Sketch", "Body",
    ),
    "KiCad": (
        "Route", "Via", "Track Width", "Highlight Net", "DRC", "Fill Zones",
        "3D View", "Update PCB", "Place Symbol", "Wire", "Label",
        "Annotate", "ERC", "Generate BOM",
    ),
    "Visual Studio": (
        "Build", "Rebuild", "Debug", "Step Into", "Step Over", "Step Out",
        "Start Debugging", "Stop Debugging", "Open Terminal",
        "Git Commit", "Git Push", "Git Pull",
    ),
    "Outlook": (
        "Nowa wiadomość", "Odpowiedz", "Odpowiedz wszystkim", "Prześlij dalej",
        "Nowe spotkanie", "Kalendarz", "Kontakty", "Zadania", "Teams Meeting",
    ),
    "Teams": (
        "Mute", "Unmute", "Camera On", "Camera Off", "Share Screen",
        "Raise Hand", "Chat", "Calendar",
    ),
}


def append_preset(buttons: tuple[Button, ...], preset: str) -> tuple[Button, ...]:
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset: {preset}")
    existing = {button.name.strip().casefold() for button in buttons}
    additions = []
    for name in PRESETS[preset]:
        if name.casefold() not in existing:
            additions.append(Button(uuid4().hex, name))
            existing.add(name.casefold())
    return buttons + tuple(additions)
