"""FreeCAD 1.1 shortcut profile, using separately licensed upstream artwork."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from .profiles import PAGE_SIZE, Button, Page, Profile

PROFILE_NAME = "FreeCAD - Workbenches"
ICON_DIRECTORY = Path(__file__).parent / "assets" / "freecad"

# Label, upstream icon name, and default FreeCAD 1.1 shortcut.
VIEWS = (
    ("Front", "view-front", "1"), ("Rear", "view-rear", "4"),
    ("Left", "view-left", "6"), ("Right", "view-right", "3"),
    ("Top", "view-top", "2"), ("Bottom", "view-bottom", "5"),
    ("Isometric", "view-axonometric", "0"), ("Fit All", "zoom-all", "V, F"),
)
EDIT = (
    ("Save", "document-save", "Ctrl+S"), ("Undo", "edit-undo", "Ctrl+Z"),
    ("Redo", "edit-redo", "Ctrl+Y"),
)
PART_DESIGN = (
    ("Pad", "PartDesign_Pad", ""), ("Pocket", "PartDesign_Pocket", ""),
    ("Fillet", "PartDesign_Fillet", ""), ("Chamfer", "PartDesign_Chamfer", ""),
    ("Revolution", "PartDesign_Revolution", ""), ("Groove", "PartDesign_Groove", ""),
    ("Hole", "PartDesign_Hole", ""), ("Mirror", "PartDesign_Mirrored", ""),
    ("Linear Pattern", "PartDesign_LinearPattern", ""), ("Polar Pattern", "PartDesign_PolarPattern", ""),
)
PAGES = (
    ("Part Design", PART_DESIGN + VIEWS + EDIT),
    ("Part", VIEWS + EDIT),
    ("Sketcher", (
        ("Line", "Sketcher_CreateLine", "G, L"), ("Polyline", "Sketcher_CreatePolyline", "G, M"),
        ("Circle", "Sketcher_CreateCircle", "G, C"), ("Arc", "Sketcher_CreateArc", "G, A"),
        ("Rectangle", "Sketcher_CreateRectangle", "G, R"), ("Trim", "Sketcher_Trimming", "G, T"),
        ("Extend", "Sketcher_Extend", "G, Q"), ("Coincident", "Constraint_Coincident", "C"),
        ("Parallel", "Constraint_Parallel", "P"), ("Perpendicular", "Constraint_Perpendicular", "N"),
        ("Horizontal", "Constraint_Horizontal", "H"), ("Vertical", "Constraint_Vertical", "V"),
        ("Equal", "Constraint_EqualLength", "E"), ("Distance", "Constraint_Length", "K, D"),
    )),
    ("Draft", (
        ("Line", "Draft_Line", "L, I"), ("Polyline", "Draft_Wire", "P, L"),
        ("Circle", "Draft_Circle", "C, I"), ("Arc", "Draft_Arc", "A, R"),
        ("Rectangle", "Draft_Rectangle", "R, E"), ("Move", "Draft_Move", "M, V"),
        ("Rotate", "Draft_Rotate", "R, O"), ("Clone", "Draft_Clone", "C, L"),
        ("Dimension", "Draft_Dimension", "D, I"),
    )),
    ("Spreadsheet", (
        ("Bold", "SpreadsheetStyleBold", "Ctrl+B"), ("Italic", "SpreadsheetStyleItalic", "Ctrl+I"),
        ("Underline", "SpreadsheetStyleUnderline", "Ctrl+U"), ("Set Alias", "SpreadsheetAlias", "Ctrl+Shift+A"),
        ("Cut", "edit-cut", "Ctrl+X"), ("Copy", "edit-copy", "Ctrl+C"),
        ("Paste", "edit-paste", "Ctrl+V"),
    )),
    ("Assembly", (
        ("Insert Component", "Assembly_InsertLink", "I"), ("Fixed Joint", "Assembly_CreateJointFixed", "F"),
        ("Revolute Joint", "Assembly_CreateJointRevolute", "R"),
        ("Cylindrical Joint", "Assembly_CreateJointCylindrical", "C"),
        ("Slider Joint", "Assembly_CreateJointSlider", "S"), ("Ball Joint", "Assembly_CreateJointBall", "B"),
        ("Distance Joint", "Assembly_CreateJointDistance", "D"),
        ("Toggle Grounded", "Assembly_ToggleGrounded", "G"), ("Solve", "Assembly_SolveAssembly", "Z"),
        ("Exploded View", "Assembly_ExplodedView", "E"), ("Bill of Materials", "Assembly_BillOfMaterials", "O"),
    )),
)

# Commands without a verified shortcut are deliberately left unassigned.
EXTRA_PAGES = (
    ("Part Design - More", (
        ("Body", "PartDesign_Body"), ("New Sketch", "Sketcher_NewSketch"),
        ("Datum Plane", "PartDesign_Plane"), ("Datum Line", "PartDesign_Line"),
        ("Datum Point", "PartDesign_Point"), ("Coordinate System", "PartDesign_CoordinateSystem"),
        ("Shape Binder", "PartDesign_ShapeBinder"), ("SubShape Binder", "PartDesign_SubShapeBinder"),
        ("Additive Loft", "PartDesign_AdditiveLoft"), ("Additive Pipe", "PartDesign_AdditivePipe"),
        ("Additive Helix", "PartDesign_AdditiveHelix"), ("Subtractive Loft", "PartDesign_SubtractiveLoft"),
        ("Subtractive Pipe", "PartDesign_SubtractivePipe"), ("Subtractive Helix", "PartDesign_SubtractiveHelix"),
        ("Multi Transform", "PartDesign_MultiTransform"), ("Scaled", "PartDesign_Scaled"),
        ("Draft", "PartDesign_Draft"), ("Thickness", "PartDesign_Thickness"),
        ("Boolean", "PartDesign_Boolean"), ("Clone", "PartDesign_Clone"),
    )),
    ("Part - Modeling", (
        ("Union", "Part_Fuse"), ("Cut", "Part_Cut"), ("Intersection", "Part_Common"),
        ("Boolean Fragments", "Part_BooleanFragments"), ("Slice", "Part_Slice"),
        ("Section", "Part_Section"), ("Cross Sections", "Part_CrossSections"),
        ("Extrude", "Part_Extrude"), ("Revolve", "Part_Revolve"),
        ("Sweep", "Part_Sweep"), ("Loft", "Part_Loft"),
        ("Fillet", "Part_Fillet"), ("Chamfer", "Part_Chamfer"),
        ("Thickness", "Part_Thickness"), ("3D Offset", "Part_Offset"),
        ("2D Offset", "Part_Offset2D"), ("Mirror", "Part_Mirror"),
        ("Scale", "Part_Scale"), ("Make Solid", "Part_MakeSolid"),
        ("Refine Shape", "Part_Refine_Shape"), ("Check Geometry", "Part_CheckGeometry"),
        ("Compound", "Part_Compound"), ("Explode Compound", "Part_ExplodeCompound"),
        ("Defeaturing", "Part_Defeaturing"), ("Section Cut", "Part_SectionCut"),
        ("Random Color", "Std_RandomColor"),
    )),
    ("Part - Primitives", (
        ("Box", "Part_Box_Parametric"), ("Cylinder", "Part_Cylinder_Parametric"),
        ("Sphere", "Part_Sphere_Parametric"), ("Cone", "Part_Cone_Parametric"),
        ("Torus", "Part_Torus_Parametric"), ("Prism", "Part_Prism_Parametric"),
        ("Wedge", "Part_Wedge_Parametric"), ("Ellipsoid", "Part_Ellipsoid_Parametric"),
        ("Tube", "Part_Tube_Parametric"), ("Plane", "Part_Plane_Parametric"),
        ("Point", "Part_Point_Parametric"), ("Line", "Part_Line_Parametric"),
        ("Circle", "Part_Circle_Parametric"), ("Ellipse", "Part_Ellipse_Parametric"),
        ("Polygon", "Part_Polygon_Parametric"), ("Helix", "Part_Helix_Parametric"),
        ("Spiral", "Part_Spiral_Parametric"),
    )),
    ("Sketcher - More", (
        ("New Sketch", "Sketcher_NewSketch"), ("Edit Sketch", "Sketcher_EditSketch"),
        ("Close Sketch", "Sketcher_LeaveSketch"), ("Validate Sketch", "Sketcher_ValidateSketch"),
        ("Section View", "Sketcher_ViewSection"), ("Point", "Sketcher_CreatePoint"),
        ("Ellipse", "Sketcher_CreateEllipseByCenter"), ("3-point Circle", "Sketcher_Create3PointCircle"),
        ("3-point Arc", "Sketcher_Create3PointArc"), ("Slot", "Sketcher_CreateSlot"),
        ("Polygon", "Sketcher_CreateRegularPolygon"), ("B-spline", "Sketcher_CreateBSpline"),
        ("Fillet", "Sketcher_CreateFillet"), ("Chamfer", "Sketcher_CreateChamfer"),
        ("Radius", "Constraint_Radius"), ("Diameter", "Constraint_Diameter"),
        ("Tangent", "Constraint_Tangent"), ("Symmetric", "Constraint_Symmetric"),
        ("Lock", "Constraint_Lock"), ("Point on Object", "Constraint_PointOnObject"),
        ("Horizontal Distance", "Constraint_HorizontalDistance"),
        ("Vertical Distance", "Constraint_VerticalDistance"), ("Angle", "Constraint_InternalAngle"),
        ("Block", "Constraint_Block"),
    )),
    ("Draft - More", (
        ("Point", "Draft_Point"), ("Ellipse", "Draft_Ellipse"),
        ("Polygon", "Draft_Polygon"), ("B-spline", "Draft_BSpline"),
        ("Bezier Curve", "Draft_BezCurve"), ("Text", "Draft_Text"),
        ("Label", "Draft_Label"), ("Shape String", "Draft_ShapeString"),
        ("Angular Dimension", "Draft_DimensionAngular"), ("Radius Dimension", "Draft_DimensionRadius"),
        ("Array", "Draft_Array"), ("Polar Array", "Draft_PolarArray"),
        ("Circular Array", "Draft_CircularArray"), ("Path Array", "Draft_PathArray"),
        ("Point Array", "Draft_PointArray"), ("Mirror", "Draft_Mirror"),
        ("Scale", "Draft_Scale"), ("Offset", "Draft_Offset"),
        ("Trim/Extend", "Draft_Trimex"), ("Fillet", "Draft_Fillet"),
        ("Stretch", "Draft_Stretch"), ("Split", "Draft_Split"),
        ("Upgrade", "Draft_Upgrade"), ("Downgrade", "Draft_Downgrade"),
        ("Draft to Sketch", "Draft_Draft2Sketch"), ("Edit", "Draft_Edit"),
    )),
    ("Spreadsheet - More", (
        ("New Spreadsheet", "Spreadsheet"), ("Import", "SpreadsheetImport"),
        ("Export", "SpreadsheetExport"), ("Merge Cells", "SpreadsheetMergeCells"),
        ("Split Cell", "SpreadsheetSplitCell"), ("Align Left", "SpreadsheetAlignLeft"),
        ("Align Center", "SpreadsheetAlignCenter"), ("Align Right", "SpreadsheetAlignRight"),
        ("Align Top", "SpreadsheetAlignTop"), ("Align Middle", "SpreadsheetAlignVCenter"),
        ("Align Bottom", "SpreadsheetAlignBottom"),
    )),
    ("Assembly - More", (
        ("Activate Assembly", "Assembly_ActivateAssembly"),
        ("Planar Joint", "Assembly_CreateJointPlanar"), ("Screw Joint", "Assembly_CreateJointScrew"),
        ("Angle Joint", "Assembly_CreateJointAngle"), ("Parallel Joint", "Assembly_CreateJointParallel"),
        ("Perpendicular Joint", "Assembly_CreateJointPerpendicular"),
        ("Tangent Joint", "Assembly_CreateJointTangent"), ("Gears Joint", "Assembly_CreateJointGears"),
        ("Pulleys Joint", "Assembly_CreateJointPulleys"), ("Rack and Pinion", "Assembly_CreateJointRackPinion"),
        ("Create Simulation", "Assembly_CreateSimulation"), ("Export ASMT", "Assembly_ExportASMT"),
    )),
    ("FreeCAD - Utilities", (("Sync FreeCAD shortcuts", "DreamPad_SyncShortcuts"),)),
)

_SHORTCUT_KEYS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") + tuple(f"F{number}" for number in range(1, 25))
_SUGGESTED_SHORTCUT_MODIFIERS = ("Ctrl+Alt+Shift", "Ctrl+Shift", "Alt+Shift")


def _suggested_shortcuts() -> dict[str, str]:
    actions = (action for _, page_actions in (*PAGES, *EXTRA_PAGES) for action in page_actions)
    icons = dict.fromkeys(action[1] for action in actions if len(action) == 2 or not action[2])
    candidates = (
        f"{modifiers}+{key}"
        for modifiers in _SUGGESTED_SHORTCUT_MODIFIERS
        for key in _SHORTCUT_KEYS
    )
    suggestions: dict[str, str] = {}
    for icon in icons:
        try:
            suggestions[icon] = next(candidates)
        except StopIteration as exc:
            raise ValueError("Not enough suggested FreeCAD shortcuts for the profile.") from exc
    return suggestions


SUGGESTED_SHORTCUTS = _suggested_shortcuts()
SYNC_ICON_NAME = "DreamPad_SyncShortcuts"


def expand_freecad_profile(profile: Profile) -> Profile:
    buttons = list(profile.buttons)
    pages = list(profile.pages)
    for index, button in enumerate(buttons):
        icon = {("Construct", "G, N"): "Sketcher_ToggleConstruction",
                ("Projection", "G, X"): "Sketcher_Projection"}.get((button.name, button.shortcut))
        if icon and not button.icon:
            path = ICON_DIRECTORY / f"{icon}.png"
            if not path.is_file():
                raise ValueError(f"FreeCAD icon is missing: {path}")
            buttons[index] = replace(button, name="", description=button.description or button.name, icon=str(path))
    parts = ((base_name if start == 0 else f"{base_name} (cont.)", actions[start:start + PAGE_SIZE])
             for base_name, actions in EXTRA_PAGES for start in range(0, len(actions), PAGE_SIZE))
    for page_name, actions in parts:
        matching = [page for page in pages if page.name == page_name]
        if len(matching) > 1:
            raise ValueError(f'Multiple FreeCAD pages named "{page_name}".')
        page = matching[0] if matching else Page(page_name, (None,) * PAGE_SIZE)
        by_id = {button.id: button for button in buttons}
        existing = {Path(by_id[identifier].icon).stem for identifier in page.slots
                    if identifier is not None and identifier in by_id and by_id[identifier].icon}
        slots = list(page.slots)
        for label, icon in actions:
            path = ICON_DIRECTORY / f"{icon}.png"
            if not path.is_file():
                raise ValueError(f"FreeCAD icon is missing: {path}")
            if icon in existing:
                continue
            if None not in slots:
                raise ValueError(f'FreeCAD page "{page_name}" has no free slots.')
            shortcut = SUGGESTED_SHORTCUTS[icon]
            identifier = uuid4().hex
            buttons.append(Button(
                identifier, "", description=f"{label} (suggested: {shortcut})", color="#283451",
                icon=str(path), shortcut=shortcut,
            ))
            slots[slots.index(None)] = identifier
            existing.add(icon)
        updated_page = replace(page, slots=tuple(slots))
        if matching:
            pages[pages.index(page)] = updated_page
        else:
            pages.append(updated_page)
    return replace(profile, buttons=tuple(buttons), pages=tuple(pages))


def create_freecad_profile(profiles: list[Profile]) -> list[Profile]:
    if any(profile.name.casefold() == PROFILE_NAME.casefold() for profile in profiles):
        raise ValueError(f'The profile "{PROFILE_NAME}" already exists.')
    buttons: list[Button] = []
    pages: list[Page] = []
    for page_name, actions in PAGES:
        for start in range(0, len(actions), PAGE_SIZE):
            identifiers = []
            for label, icon, shortcut in actions[start:start + PAGE_SIZE]:
                path = ICON_DIRECTORY / f"{icon}.png"
                if not path.is_file():
                    raise ValueError(f"FreeCAD icon is missing: {path}")
                identifier = uuid4().hex
                identifiers.append(identifier)
                if not shortcut:
                    shortcut = SUGGESTED_SHORTCUTS[icon]
                    description = f"{label} (suggested: {shortcut})"
                else:
                    description = f"{label} ({shortcut})"
                buttons.append(Button(
                    identifier, "", description=description, color="#283451",
                    icon=str(path), shortcut=shortcut, action_type="macro" if "," in shortcut else "shortcut",
                ))
            name = page_name if start == 0 else f"{page_name} (cont.)"
            pages.append(Page(name, tuple(identifiers) + (None,) * (PAGE_SIZE - len(identifiers))))
    updated = [
        replace(profile, executables=tuple(exe for exe in profile.executables if exe.casefold() != "freecad.exe"))
        for profile in profiles
    ]
    updated.append(expand_freecad_profile(
        Profile(uuid4().hex, PROFILE_NAME, ("freecad.exe",), tuple(buttons), tuple(pages))
    ))
    return updated
