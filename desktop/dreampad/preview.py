"""Read-only, paginated preview of a profile's button labels and local PNGs."""

from pathlib import Path
import stat

from PySide6.QtCore import QDate, QRectF, QSize, QTime, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from .localization import LocalizedLabel, language_for, translate, translate_widgets

from .profiles import (
    APPLICATION_ICON, DEFAULT_ACTION_ICONS, FOLDER_ICON, HOME_SIZE, LABELLED_ICONS, LIBRARY_ICON_NAMES, PAGE_SIZE,
    WINDOW_LAYOUT_ICON, Button, Profile, default_action_icon, is_health_page, is_home_page,
)


COLUMNS = 5
ROWS = 4
MAX_ICON_BYTES = 16 * 1024 * 1024
MAX_ICON_DIMENSION = 4096
PREVIEW_ICON_SIZE = QSize(48, 48)
FOLDER_PREVIEW_ICON_SIZE = QSize(98, 70)
ICON_LIBRARY = Path(__file__).parent / "assets" / "icons"


def button_icon_reference(button: Button) -> tuple[str, str]:
    if button.action_type == "clock":
        return "", ""
    reference = button.icon.strip() or default_action_icon(button)
    if reference in LABELLED_ICONS:
        return reference, button.name.strip()
    return (reference, "") if not button.name.strip() else ("", "")


def draw_action_label(painter: QPainter, bounds: QRectF, label: str) -> None:
    if not label.strip():
        return
    font = QFont("Segoe UI")
    font.setBold(True)
    font.setPixelSize(max(10, min(18, int(bounds.height() * 0.18))))
    painter.setFont(font)
    available = max(1, int(bounds.width() - 8))
    text = QFontMetrics(font).elidedText(label, Qt.TextElideMode.ElideRight, available)
    text_width = min(available, QFontMetrics(font).horizontalAdvance(text) + 10)
    badge = QRectF(bounds.center().x() - text_width / 2, bounds.top() + bounds.height() * 0.73,
                   text_width, bounds.height() * 0.24)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#304D8C"))
    painter.drawRoundedRect(badge, 4, 4)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)


def draw_icon_label(painter: QPainter, reference: str, bounds: QRectF, label: str) -> None:
    if reference in (FOLDER_ICON, WINDOW_LAYOUT_ICON):
        draw_folder_label(painter, bounds, label)
    else:
        draw_action_label(painter, bounds, label)


def load_png_image(reference: str, base: Path, size: QSize) -> tuple[QImage, str]:
    if reference.replace("/", "\\").startswith("\\\\") or "://" in reference:
        return QImage(), "Network paths and URLs are not supported."
    asset = "folder.png" if reference == FOLDER_ICON else "dreampad.png"
    if reference.startswith("dreampad:") and (
        reference[9:] in LIBRARY_ICON_NAMES
        or reference in DEFAULT_ACTION_ICONS.values() and reference not in (FOLDER_ICON, APPLICATION_ICON)
    ):
        path = ICON_LIBRARY / f"{reference[9:]}.png"
    else:
        path = Path(__file__).parent / "assets" / asset if reference in (FOLDER_ICON, APPLICATION_ICON) else Path(reference)
    if not path.is_absolute():
        path = base / path
    try:
        info = path.stat()
    except (OSError, ValueError) as exc:
        return QImage(), f"Cannot access file: {exc}"
    if not stat.S_ISREG(info.st_mode):
        return QImage(), "Icon must be a regular file."
    if info.st_size > MAX_ICON_BYTES:
        return QImage(), "PNG file exceeds 16 MiB."
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    if not reader.canRead():
        return QImage(), f"Cannot read image: {reader.errorString()}"
    if bytes(reader.format()).lower() != b"png":
        return QImage(), "Image must be PNG."
    dimensions = reader.size()
    if not dimensions.isValid():
        return QImage(), f"Cannot read image dimensions: {reader.errorString()}"
    if dimensions.width() > MAX_ICON_DIMENSION or dimensions.height() > MAX_ICON_DIMENSION:
        return QImage(), "PNG dimensions must not exceed 4096 × 4096."
    reader.setScaledSize(dimensions.scaled(size, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return QImage(), f"Cannot decode PNG: {reader.errorString()}"
    return image, ""


def draw_folder_label(painter: QPainter, bounds: QRectF, label: str) -> None:
    if not label.strip():
        return
    font = QFont("Segoe UI")
    font.setBold(True)
    available = max(1, int(bounds.width() - 12))
    for size in range(min(18, max(10, int(bounds.height() * 0.26))), 9, -1):
        font.setPixelSize(size)
        if QFontMetrics(font).horizontalAdvance(label) <= available:
            break
    painter.setFont(font)
    text = QFontMetrics(font).elidedText(label, Qt.TextElideMode.ElideRight, available)
    text_bounds = QRectF(bounds.left() + 6, bounds.top() + bounds.height() * 0.48,
                         bounds.width() - 12, bounds.height() * 0.43)
    painter.setPen(QColor("#302C5B"))
    painter.drawText(text_bounds.translated(0, 1), Qt.AlignmentFlag.AlignCenter, text)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(text_bounds, Qt.AlignmentFlag.AlignCenter, text)


def load_icon(reference: str, base: Path, label: str = "") -> tuple[QIcon, str]:
    size = FOLDER_PREVIEW_ICON_SIZE if reference in LABELLED_ICONS else PREVIEW_ICON_SIZE
    image, error = load_png_image(reference, base, size)
    if error:
        return QIcon(), error
    if reference in LABELLED_ICONS and label.strip():
        painter = QPainter(image)
        if not painter.isActive():
            return QIcon(), "Cannot render the icon label."
        draw_icon_label(painter, reference, QRectF(image.rect()), label)
        painter.end()
    pixmap = QPixmap.fromImage(image)
    icon = QIcon()
    icon.addPixmap(pixmap, QIcon.Mode.Normal)
    icon.addPixmap(pixmap, QIcon.Mode.Disabled)
    return icon, ""


class ProfilePreview(QDialog):
    def __init__(
        self, profile: Profile, parent: QWidget | None = None, *,
        icon_base: Path | None = None, initial_page: int = 0,
    ) -> None:
        super().__init__(parent)
        if not 0 <= initial_page < len(profile.pages):
            raise ValueError("Initial preview page is out of range.")
        self.profile = profile
        self.icon_base = icon_base if icon_base is not None else Path.cwd()
        self.page = initial_page
        self.setWindowTitle(translate(self, f"Preview: {profile.name}"))
        self.resize(1024, 600)
        self.grid = QGridLayout()
        for column in range(COLUMNS):
            self.grid.setColumnStretch(column, 1)
        for row in range(ROWS):
            self.grid.setRowStretch(row, 1)
        self.home_clock = LocalizedLabel()
        self.home_clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.home_clock.setFrameShape(QFrame.Shape.StyledPanel)
        self.home_volume = QFrame()
        volume_layout = QVBoxLayout(self.home_volume)
        volume_layout.addWidget(QLabel("VOLUME"))
        volume_layout.addWidget(QLabel("50%"))
        for name, reference in (("Volume up", "volume-up"), ("Volume down", "volume-down"),
                                ("Mute", "volume-mute")):
            button = QPushButton()
            icon, error = load_icon(f"dreampad:{reference}", self.icon_base)
            button.setAccessibleName(translate(self, name))
            button.setToolTip(f"{translate(self, name)}: {error}" if error else translate(self, name))
            button.setIcon(icon)
            button.setIconSize(QSize(64, 48))
            button.setEnabled(False)
            volume_layout.addWidget(button, 1)
        self.grid.addWidget(self.home_clock, 0, 0, 5, 3)
        self.grid.addWidget(self.home_volume, 0, 5, 5, 1)
        self.tiles: list[QPushButton] = []
        for index in range(PAGE_SIZE):
            tile = QPushButton()
            tile.setProperty("userText", True)
            tile.setEnabled(False)
            tile.setIconSize(PREVIEW_ICON_SIZE)
            tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.grid.addWidget(tile, index // COLUMNS, index % COLUMNS)
            self.tiles.append(tile)
        self.health_cards: list[QLabel] = []
        self.health_computer = QFrame()
        computer_grid = QGridLayout(self.health_computer)
        computer_grid.addWidget(QLabel("Computer"), 0, 0, 1, 2)
        for index, name in enumerate(("CPU", "RAM", "GPU memory", "Network")):
            card = QLabel(f"{name}\n\n--")
            card.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card.setFrameShape(QFrame.Shape.StyledPanel)
            computer_grid.addWidget(card, 1 + index // 2, index % 2)
            self.health_cards.append(card)
        disk_card = QLabel("Local disks\n--")
        disk_card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        disk_card.setFrameShape(QFrame.Shape.StyledPanel)
        computer_grid.addWidget(disk_card, 3, 0, 1, 2)
        self.health_cards.append(disk_card)
        self.health_device = QFrame()
        device_layout = QVBoxLayout(self.health_device)
        self.health_device_heading = QLabel("DreamPad")
        device_layout.addWidget(self.health_device_heading)
        device_card = QLabel("CPU\n--\n\nRAM\n--\n\nPSRAM\n--\n\nSD card\n--")
        device_card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        device_card.setFrameShape(QFrame.Shape.StyledPanel)
        device_layout.addWidget(device_card, 1)
        self.grid.addWidget(self.health_device, 0, 0, 5, 3)
        self.grid.addWidget(self.health_computer, 0, 3, 5, 3)
        self.health_cards.append(device_card)
        self.previous = QPushButton("Previous")
        self.next = QPushButton("Next")
        self.page_label = LocalizedLabel()
        self.page_name = LocalizedLabel()
        self.page_name.setTextFormat(Qt.TextFormat.PlainText)
        self.icon_warning = LocalizedLabel()
        self.previous.clicked.connect(self.show_previous)
        self.next.clicked.connect(self.show_next)
        navigation = QHBoxLayout()
        navigation.addWidget(self.previous)
        navigation.addWidget(self.page_label)
        navigation.addWidget(self.next)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Preview only: buttons do not execute actions."))
        layout.addWidget(self.page_name)
        layout.addLayout(self.grid)
        layout.addWidget(self.icon_warning)
        layout.addLayout(navigation)
        self.render_page()
        translate_widgets(self, language_for(self))

    @property
    def page_count(self) -> int:
        return len(self.profile.pages)

    def render_page(self) -> None:
        page = self.profile.pages[self.page]
        home = is_home_page(self.profile, self.page)
        health = is_health_page(self.profile, self.page)
        self.home_clock.setVisible(home)
        self.home_volume.setVisible(home)
        self.health_device.setVisible(health)
        self.health_computer.setVisible(health)
        for card in self.health_cards:
            card.setVisible(health)
        if home:
            self.home_clock.setText(
                f"CURRENT TIME\n\n{QTime.currentTime().toString('HH:mm')}\n\n"
                f"{QDate.currentDate().toString('yyyy-MM-dd')}\n\nSCREEN 100%"
            )
        self.grid.setRowStretch(4, int(home or health))
        self.grid.setRowStretch(5, int(health))
        by_id = {button.id: button for button in self.profile.buttons}
        errors = 0
        for index, tile in enumerate(self.tiles):
            if health or (home and index >= HOME_SIZE):
                tile.hide()
                continue
            if home:
                self.grid.addWidget(tile, index // 2, 3 + index % 2)
            else:
                self.grid.addWidget(tile, index // COLUMNS, index % COLUMNS)
            tile.setIcon(QIcon())
            tile.setIconSize(PREVIEW_ICON_SIZE)
            identifier = page.slots[index]
            if identifier is not None:
                button = by_id[identifier]
                reference, label = button_icon_reference(button)
                tile.setAccessibleName(button.name or button.description)
                tile.setText("" if reference else button.name)
                tooltip = button.description
                if reference:
                    icon, error = load_icon(reference, self.icon_base, label)
                    if error:
                        errors += 1
                        tooltip = f"{tooltip}\nIcon: {error}".strip()
                    else:
                        tile.setIcon(icon)
                        if reference in LABELLED_ICONS:
                            tile.setIconSize(FOLDER_PREVIEW_ICON_SIZE)
                tile.setToolTip(tooltip)
                background = "transparent" if not tile.icon().isNull() else button.color
                tile.setStyleSheet(
                    f"QPushButton:disabled {{ background-color: {background}; color: white; border: 0; }}"
                )
                tile.show()
            else:
                tile.setText("")
                tile.setAccessibleName("")
                tile.setToolTip("")
                tile.setStyleSheet("")
                tile.setVisible(home)
        self.page_name.setText(f"Page name: {page.name}")
        self.icon_warning.setText(f"Icons unavailable: {errors}. Hover over a tile for details.")
        self.icon_warning.setVisible(errors > 0)
        self.page_label.setText(f"Page {self.page + 1} / {self.page_count}")
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < self.page_count)

    def show_previous(self) -> None:
        if self.page > 0:
            self.page -= 1
            self.render_page()

    def show_next(self) -> None:
        if self.page + 1 < self.page_count:
            self.page += 1
            self.render_page()
