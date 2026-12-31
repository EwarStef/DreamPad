"""Regenerate the bundled DreamPad icon library from its vector artwork."""

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from .preview import ICON_LIBRARY, load_png_image
from .profiles import DEFAULT_ACTION_ICONS, LIBRARY_ICON_NAMES


SPEAKER = '<path fill="#526AB4" d="M25 35H43L62 20V76L43 61H25Z"/>'
WAVES = '<path fill="none" d="M72 34Q84 48 72 62 M80 25Q101 48 80 71"/>'
PAGE = '<path fill="#304D8C" d="M34 9H91L108 26V80H34Z"/><path fill="none" d="M90 10V27H107"/>'
ART = {
    "folder": '<path fill="#526AB4" d="M12 19H61L73 31H148V95H12Z"/><path fill="#304D8C" d="M12 38H148L140 105H20Z"/><path d="M26 50H134"/>',
    "shortcut": '<rect fill="#304D8C" x="20" y="15" width="120" height="65" rx="10"/><path d="M35 32H41M53 32H59M71 32H77M89 32H95M107 32H113M35 46H41M53 46H59M71 46H77M89 46H95M107 46H113M52 62H108"/>',
    "macro": '<rect fill="#304D8C" x="20" y="15" width="120" height="65" rx="10"/><path d="M35 32H41M53 32H59M71 32H77M89 32H95M35 46H41M53 46H59M71 46H77M51 62H91"/><path fill="#8CF0CD" d="M105 48L130 63 105 78Z"/>',
    "script": '<rect fill="#304D8C" x="24" y="12" width="112" height="72" rx="10"/><path stroke="#8CF0CD" d="M40 32L55 47 40 62M67 63H110"/>',
    "integration": '<path fill="#304D8C" d="M29 24H57Q57 10 69 10T81 24H103V44Q118 44 118 57T103 70V84H29V65Q42 65 42 53T29 41Z"/><circle fill="#8CF0CD" cx="70" cy="55" r="10"/>',
    "website": '<circle fill="#304D8C" cx="80" cy="48" r="39"/><ellipse fill="none" cx="80" cy="48" rx="19" ry="39"/><path stroke="#8CF0CD" d="M42 48H118M49 28H111M49 68H111"/>',
    "navigate": '<rect fill="#304D8C" x="26" y="10" width="78" height="70" rx="8"/><path d="M42 27H86M42 40H70"/><path fill="#8CF0CD" d="M76 53H108V40L136 64 108 86V74H76Z"/>',
    "window-layout": '<rect fill="#526AB4" x="16" y="24" width="90" height="64" rx="8"/><rect fill="#304D8C" x="54" y="8" width="90" height="64" rx="8"/><path stroke="#8CF0CD" d="M55 27H143M67 18H73"/>',
    "volume-up": SPEAKER + WAVES + '<path stroke="#8CF0CD" d="M116 36V62M103 49H129"/>',
    "volume-down": SPEAKER + WAVES + '<path stroke="#8CF0CD" d="M103 49H129"/>',
    "volume-mute": SPEAKER + '<path stroke="#8CF0CD" d="M79 34L105 62M105 34L79 62"/>',
    "volume-on": SPEAKER + WAVES,
    "play": '<path fill="#8CF0CD" d="M52 14L114 48 52 82Z"/>',
    "pause": '<rect fill="#8CF0CD" x="48" y="15" width="21" height="66" rx="4"/><rect fill="#8CF0CD" x="91" y="15" width="21" height="66" rx="4"/>',
    "play-pause": '<path fill="#8CF0CD" d="M25 18L77 48 25 78Z"/><rect fill="#526AB4" x="94" y="19" width="12" height="58" rx="3"/><rect fill="#526AB4" x="119" y="19" width="12" height="58" rx="3"/>',
    "stop": '<rect fill="#8CF0CD" x="47" y="15" width="66" height="66" rx="8"/>',
    "next-track": '<path fill="#8CF0CD" d="M35 17L85 48 35 79Z"/><path d="M106 20V76"/>',
    "previous-track": '<path fill="#8CF0CD" d="M125 17L75 48 125 79Z"/><path d="M54 20V76"/>',
    "copy": '<rect fill="#304D8C" x="35" y="12" width="65" height="62" rx="6"/><rect fill="#526AB4" x="58" y="26" width="65" height="62" rx="6"/><path d="M70 43H108M70 56H108M70 69H96"/>',
    "paste": '<rect fill="#304D8C" x="39" y="14" width="82" height="75" rx="8"/><rect fill="#8CF0CD" x="59" y="8" width="42" height="18" rx="5"/><path d="M56 42H103M56 56H103M56 70H92"/>',
    "cut": '<circle fill="#304D8C" cx="47" cy="29" r="13"/><circle fill="#304D8C" cx="47" cy="69" r="13"/><path d="M58 37L119 76M58 61L119 22"/>',
    "undo": '<path fill="none" d="M47 29H90Q119 29 119 52T94 75H67"/><path fill="#8CF0CD" d="M48 13L27 29 48 46Z"/>',
    "redo": '<path fill="none" d="M113 29H70Q41 29 41 52T66 75H93"/><path fill="#8CF0CD" d="M112 13L133 29 112 46Z"/>',
    "save": '<path fill="#304D8C" d="M36 12H113L125 24V85H36Z"/><path fill="#8CF0CD" d="M53 12H102V38H53Z"/><rect fill="#526AB4" x="51" y="52" width="59" height="33" rx="3"/>',
    "save-as": '<path fill="#304D8C" d="M30 12H99L110 23V80H30Z"/><path fill="#8CF0CD" d="M46 12H88V35H46Z"/><path stroke="#8CF0CD" d="M83 76L120 39M111 37L123 49"/>',
    "print": '<path fill="#526AB4" d="M47 10H113V36H47Z"/><rect fill="#304D8C" x="27" y="32" width="106" height="39" rx="8"/><path fill="#8CF0CD" d="M48 60H112V87H48Z"/><path d="M58 70H102"/>',
    "search": '<circle fill="#304D8C" cx="70" cy="40" r="28"/><path stroke="#8CF0CD" d="M91 61L120 85"/>',
    "select-all": '<rect fill="#304D8C" x="31" y="12" width="98" height="75" rx="8" stroke-dasharray="8 6"/><path stroke="#8CF0CD" d="M52 49L69 65 108 29"/>',
    "open": '<path fill="#304D8C" d="M26 26V76H132V35H77L66 25Z"/><path fill="#526AB4" d="M24 80L40 42H137L122 80Z"/>',
    "new": PAGE + '<path stroke="#8CF0CD" d="M72 35V68M55 51H89"/>',
    "computer": '<rect fill="#304D8C" x="21" y="11" width="118" height="64" rx="8"/><path d="M80 76V87M54 88H106"/><path stroke="#8CF0CD" d="M35 59H125"/>',
    "recycle-bin": '<path fill="#304D8C" d="M43 28H117L110 84H50Z"/><path d="M36 26H124M63 18H97M65 41V70M80 41V70M95 41V70"/><path stroke="#8CF0CD" d="M68 14H92"/>',
    "lock": '<path fill="none" d="M53 40V29Q53 8 80 8T107 29V40"/><rect fill="#304D8C" x="39" y="38" width="82" height="50" rx="9"/><circle fill="#8CF0CD" cx="80" cy="58" r="5"/><path stroke="#8CF0CD" d="M80 63V73"/>',
    "settings": '<path fill="#304D8C" d="M70 10H90L94 21 104 25 115 20 128 34 123 45 127 55 138 59V78L126 82 117 89 106 84 96 88H64L54 84 43 89 34 82 22 78V59L33 55 37 45 32 34 45 20 56 25 66 21Z"/><circle fill="#8CF0CD" cx="80" cy="53" r="16"/>',
    "close": '<rect fill="#304D8C" x="35" y="9" width="90" height="78" rx="12"/><path stroke="#8CF0CD" d="M60 28L100 68M100 28L60 68"/>',
    "refresh": '<path fill="none" d="M115 35Q106 12 78 12 48 12 39 40M44 62Q54 84 81 84 111 84 121 56"/><path fill="#8CF0CD" d="M114 16L128 38 102 37ZM46 80L32 58 58 59Z"/>',
    "terminal": '<rect fill="#304D8C" x="20" y="12" width="120" height="73" rx="9"/><path stroke="#8CF0CD" d="M38 31L55 47 38 63M67 64H112"/>',
    "download": '<path fill="none" d="M31 62V79H129V62M80 12V63"/><path stroke="#8CF0CD" d="M61 46L80 65 99 46"/>',
    "upload": '<path fill="none" d="M31 62V79H129V62M80 64V12"/><path stroke="#8CF0CD" d="M61 30L80 11 99 30"/>',
    "home": '<path fill="#304D8C" d="M27 44L80 9 133 44V84H27Z"/><path fill="#8CF0CD" d="M69 84V57H91V84"/>',
    "back": '<path fill="none" d="M125 48H40"/><path stroke="#8CF0CD" d="M63 25L40 48 63 71"/>',
    "forward": '<path fill="none" d="M35 48H120"/><path stroke="#8CF0CD" d="M97 25L120 48 97 71"/>',
    "calendar": '<rect fill="#304D8C" x="31" y="19" width="98" height="69" rx="8"/><path d="M31 40H129M55 11V28M105 11V28"/><path stroke="#8CF0CD" d="M53 56H61M77 56H85M101 56H109M53 73H61M77 73H85"/>',
    "mail": '<rect fill="#304D8C" x="23" y="18" width="114" height="65" rx="8"/><path stroke="#8CF0CD" d="M28 25L80 59 132 25"/>',
    "camera": '<path fill="#304D8C" d="M25 30H52L62 18H98L108 30H135V83H25Z"/><circle fill="#526AB4" cx="80" cy="55" r="19"/><circle fill="#8CF0CD" cx="80" cy="55" r="7"/>',
    "microphone": '<rect fill="#304D8C" x="62" y="10" width="36" height="55" rx="18"/><path fill="none" stroke="#8CF0CD" d="M48 48Q48 78 80 78T112 48M80 78V88M65 88H95"/>',
    "internet": '<circle fill="#304D8C" cx="80" cy="48" r="39"/><ellipse fill="none" cx="80" cy="48" rx="18" ry="39"/><path stroke="#8CF0CD" d="M42 48H118"/>',
    "clock": '<circle fill="#304D8C" cx="80" cy="48" r="39"/><path stroke="#8CF0CD" d="M80 22V48L101 61"/>',
    "music": '<path fill="none" stroke="#8CF0CD" d="M74 68V20L117 12V59"/><ellipse fill="#526AB4" cx="60" cy="69" rx="15" ry="10"/><ellipse fill="#526AB4" cx="103" cy="60" rx="15" ry="10"/>',
    "power": '<path fill="none" d="M57 20Q35 33 42 57T80 84Q112 84 118 57T103 20"/><path stroke="#8CF0CD" d="M80 9V49"/>',
    "wifi": '<path fill="none" d="M25 33Q80 -8 135 33M41 49Q80 18 119 49M58 65Q80 46 102 65"/><circle fill="#8CF0CD" cx="80" cy="80" r="5"/>',
    "bluetooth": '<path fill="none" stroke="#8CF0CD" d="M56 23L100 68 80 86V10L100 28 56 73"/>',
    "brightness-up": '<circle fill="#526AB4" cx="70" cy="48" r="20"/><path d="M70 10V18M70 78V86M32 48H40M100 48H108M43 21L49 27M91 69L97 75M43 75L49 69M91 27L97 21"/><path stroke="#8CF0CD" d="M125 35V61M112 48H138"/>',
    "brightness-down": '<circle fill="#526AB4" cx="70" cy="48" r="20"/><path d="M70 10V18M70 78V86M32 48H40M100 48H108M43 21L49 27M91 69L97 75M43 75L49 69M91 27L97 21"/><path stroke="#8CF0CD" d="M112 48H138"/>',
    "microphone-mute": '<rect fill="#304D8C" x="62" y="10" width="36" height="55" rx="18"/><path fill="none" d="M48 48Q48 78 80 78T112 48M80 78V88M65 88H95"/><path stroke="#8CF0CD" d="M42 13L119 86"/>',
    "favorites": '<path fill="#526AB4" d="M80 9L93 36 123 40 101 60 106 88 80 74 54 88 59 60 37 40 67 36Z"/>',
    "new-project": '<path fill="#304D8C" d="M22 24H65L76 35H133V82H22Z"/><path fill="#526AB4" d="M22 82L36 42H139L125 82Z"/><path stroke="#8CF0CD" d="M83 47V72M70 59H96"/>',
    "open-project": '<path fill="#304D8C" d="M22 24H65L76 35H132V78H22Z"/><path fill="#526AB4" d="M20 82L38 44H140L122 82Z"/><path stroke="#8CF0CD" d="M61 60H101M90 49L101 60 90 71"/>',
    "import": PAGE + '<path stroke="#8CF0CD" d="M13 53H83M71 41L83 53 71 65"/>',
    "export": PAGE + '<path stroke="#8CF0CD" d="M58 53H133M121 41L133 53 121 65"/>',
    "save-all": '<path fill="#526AB4" d="M26 9H93L104 20V75H26Z"/><path fill="#304D8C" d="M51 24H117L128 35V88H51Z"/><path fill="#8CF0CD" d="M64 24H106V45H64Z"/><rect fill="#526AB4" x="65" y="58" width="48" height="30" rx="3"/>',
    "duplicate": '<rect fill="#304D8C" x="31" y="10" width="69" height="64" rx="6"/><rect fill="#526AB4" x="60" y="25" width="69" height="64" rx="6"/><path stroke="#8CF0CD" d="M94 39V75M76 57H112"/>',
    "delete": '<path fill="#304D8C" d="M43 28H117L110 84H50Z"/><path d="M36 26H124M63 18H97"/><path stroke="#8CF0CD" d="M65 43L95 70M95 43L65 70"/>',
    "rename": PAGE + '<path stroke="#8CF0CD" d="M53 62L91 24M85 22L97 34M50 66L61 63"/>',
    "zoom-in": '<circle fill="#304D8C" cx="70" cy="40" r="28"/><path d="M91 61L120 85"/><path stroke="#8CF0CD" d="M70 25V55M55 40H85"/>',
    "zoom-out": '<circle fill="#304D8C" cx="70" cy="40" r="28"/><path d="M91 61L120 85"/><path stroke="#8CF0CD" d="M55 40H85"/>',
    "replace": '<path fill="#304D8C" d="M32 13H92V43H32Z M68 53H128V83H68Z"/><path stroke="#8CF0CD" d="M46 63H29V48M114 33H131V48"/><path d="M54 23L61 35M61 23L54 35M86 63H108M86 73H108"/>',
    "preferences": '<rect fill="#304D8C" x="23" y="11" width="114" height="74" rx="9"/><path d="M40 29H120M40 48H120M40 67H120"/><circle fill="#8CF0CD" cx="62" cy="29" r="7"/><circle fill="#8CF0CD" cx="99" cy="48" r="7"/><circle fill="#8CF0CD" cx="72" cy="67" r="7"/>',
    "tools": '<path fill="#304D8C" d="M45 14Q28 22 36 40L93 88 107 75 58 31Q61 20 53 14L52 26 42 28Z"/><path stroke="#8CF0CD" d="M110 13L122 25 65 82 48 87 53 70Z"/>',
    "properties": PAGE + '<path d="M49 32H93M49 45H93M49 58H74"/><circle fill="#8CF0CD" cx="101" cy="72" r="15"/><path stroke="#304D8C" d="M101 70V79M101 64V65"/>',
    "filter": '<path fill="#304D8C" d="M24 15H136L94 55V82L66 91V55Z"/><path stroke="#8CF0CD" d="M47 29H113"/>',
    "help": '<circle fill="#304D8C" cx="80" cy="48" r="39"/><path fill="none" stroke="#8CF0CD" d="M67 33Q68 20 81 20 95 20 95 33 95 42 80 49V58"/><circle fill="#8CF0CD" cx="80" cy="72" r="3"/>',
    "color-picker": '<path fill="#304D8C" d="M111 12L148 49 130 67 119 56 70 105 53 88 102 39 91 28Z"/><path fill="#8CF0CD" d="M53 88L70 105 54 116 38 120 42 104Z"/><path fill="none" d="M101 40L119 57"/><path fill="#526AB4" d="M27 89C27 80 39 67 39 67S51 80 51 89A12 12 0 1 1 27 89Z"/>',
}

PALETTES = {
    "cyan": ("#053253", "#087DB3", "#3AE0F2", "#10BFE7"),
    "violet": ("#30205C", "#6943B4", "#E0AAFF", "#B079F1"),
    "green": ("#073E3D", "#15876D", "#78F6C3", "#2CCF9A"),
    "orange": ("#4B2812", "#BE6524", "#FFD078", "#FFAA42"),
    "pink": ("#4D1D40", "#B43E81", "#FFA7D9", "#F56CB4"),
}
ICON_COLORS = {
    **dict.fromkeys(("volume-up", "volume-down", "volume-mute", "volume-on", "music",
                     "microphone", "microphone-mute", "camera"), "violet"),
    **dict.fromkeys(("play", "pause", "play-pause", "stop", "next-track", "previous-track",
                     "download", "upload", "import", "export", "select-all"), "green"),
    **dict.fromkeys(("open", "new", "new-project", "open-project", "save", "save-as", "save-all",
                     "paste", "favorites", "brightness-up", "brightness-down", "home", "folder"), "orange"),
    **dict.fromkeys(("delete", "recycle-bin", "close", "power", "cut", "mail", "calendar",
                     "help", "replace"), "pink"),
    "color-picker": "violet",
}


def render_icon(name: str) -> QImage:
    artwork = ART[name]
    dark, mid, light, stroke = PALETTES[ICON_COLORS.get(name, "cyan")]
    artwork = (artwork.replace("#304D8C", "url(#base)")
               .replace("#526AB4", "url(#accent)")
               .replace("#8CF0CD", light))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="160" height="128" viewBox="0 0 160 128">'
           f'<defs><linearGradient id="base" x1="0" y1="0" x2="1" y2="1">'
           f'<stop stop-color="{mid}"/><stop offset="1" stop-color="{dark}"/></linearGradient>'
           f'<linearGradient id="accent" x1="0" y1="0" x2="1" y2="1">'
           f'<stop stop-color="{light}"/><stop offset="1" stop-color="{mid}"/></linearGradient></defs>'
           f'<g stroke="{stroke}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">'
           f'{artwork}</g></svg>')
    renderer = QSvgRenderer(svg.encode("utf-8"))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG artwork: {name}")
    image = QImage(320, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, 320, 256))
    painter.end()
    return image


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])
    custom_defaults = {reference.removeprefix("dreampad:") for reference in DEFAULT_ACTION_ICONS.values()} - {"application"}
    expected_art = LIBRARY_ICON_NAMES | custom_defaults
    if set(ART) != expected_art:
        raise ValueError(f"Icon catalog and artwork differ: {set(ART) ^ expected_art}")
    ICON_LIBRARY.mkdir(parents=True, exist_ok=True)
    for name in ART:
        image = render_icon(name)
        if not image.save(str(ICON_LIBRARY / f"{name}.png"), "PNG"):
            raise OSError(f"Cannot save icon: {name}")
        if name == "folder" and not image.save(str(ICON_LIBRARY.parent / "folder.png"), "PNG"):
            raise OSError("Cannot save folder icon.")
    for reference in set(DEFAULT_ACTION_ICONS.values()) - {"dreampad:folder"}:
        image, error = load_png_image(reference, ICON_LIBRARY, QSize(320, 256))
        if error or not image.save(str(ICON_LIBRARY / f"{reference[9:]}.png"), "PNG"):
            raise OSError(f"Cannot save icon {reference}: {error}")
    app.processEvents()


if __name__ == "__main__":
    main()
