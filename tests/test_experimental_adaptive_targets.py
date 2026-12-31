from dreampad.adaptive_cache import PageRef, Usage
from dreampad.app import FooterNavigationConfig
from dreampad.profiles import Button, Page, Profile
from dreampad.prefetch_scheduler import PrefetchTarget
from dreampad.experimental_adaptive_targets import (
    adaptive_targets, footer_route_targets, footer_targets, navigation_routes,
)


def test_targets_include_pinned_and_popular_pages_from_other_profiles():
    slots = (None,) * 20
    home = Profile("h", "Home", (), pages=(
        Page("home", slots, "home", "home"),
        Page("health", slots, "health", "health"),
        Page("work", slots, "buttons", "work"),
    ))
    cad = Profile("c", "CAD", (), pages=(
        Page("current", slots, "buttons", "current"),
        Page("popular", slots, "buttons", "popular"),
        Page("footer", slots, "buttons", "footer"),
        Page("unused", slots, "buttons", "unused"),
    ))
    current = PageRef("c", "current")
    targets = adaptive_targets(
        [home, cad], current=current, configured_home=None,
        footer=[PageRef("c", "footer")], active_profile="c",
        page_usage={PageRef("c", "popular"): Usage(10, 100)}, profile_usage={},
        buttons_for_page=lambda _profile, _index: (), now=100, capacity=5,
    )
    assert [target.page.id for target in targets] == ["home", "footer", "popular", "work"]
    assert targets[0].home
    assert [target.index for target in targets] == [0, 2, 1, 2]


def test_targets_never_include_current_or_disabled_profile():
    slots = (None,) * 20
    enabled = Profile("a", "CAD", (), pages=(Page("current", slots, id="1"),))
    disabled = Profile("b", "Disabled", (), pages=(Page("other", slots, id="2"),), enabled=False)
    targets = adaptive_targets(
        [enabled, disabled], current=PageRef("a", "1"), configured_home=None,
        footer=[PageRef("b", "2")], active_profile="a",
        page_usage={PageRef("b", "2"): Usage(100, 1)}, profile_usage={},
        buttons_for_page=lambda _profile, _index: (), now=1,
    )
    assert targets == ()


def test_footer_prefetch_priority_preserves_selected_pages_and_skips_current():
    slots = (None,) * 20
    home = Profile("h", "Home", (), pages=(Page("home", slots, "home", "home"),))
    work = Profile("w", "Work", (), pages=(
        Page("current", slots, id="current"), Page("first", slots, id="first"),
        Page("second", slots, id="second"),
    ))
    args = dict(
        current=PageRef("w", "current"), configured_home=None,
        footer=(PageRef("w", "second"), PageRef("w", "current"), PageRef("w", "first")),
        active_profile="w", page_usage={}, profile_usage={},
        buttons_for_page=lambda _profile, _index: (), now=1,
    )
    legacy = adaptive_targets([home, work], **args)
    preferred = adaptive_targets([home, work], **args, prioritize_footer=True)
    assert [target.page.id for target in legacy] == ["home", "second", "first"]
    assert [target.page.id for target in preferred] == ["second", "first", "home"]
    assert {target.reference for target in preferred} == {target.reference for target in legacy}


def test_footer_targets_resolve_navigation_buttons_and_ignore_invalid_actions():
    slots = (None,) * 20
    enabled = Profile("a", "CAD", (), pages=(Page("one", slots, id="1"), Page("two", slots, id="2")))
    disabled = Profile("b", "Disabled", (), pages=(Page("other", slots, id="3"),), enabled=False)
    configs = [
        FooterNavigationConfig(target_profile_id="a", target_page_id="1"),
        FooterNavigationConfig(button=Button("n", "Navigate", action_type="navigate",
                                             target_profile_id="a", target_page_id="2")),
        FooterNavigationConfig(target_profile_id="a", target_page_id="1"),
        FooterNavigationConfig(target_profile_id="b", target_page_id="3"),
        FooterNavigationConfig(target_profile_id="a", target_page_id="missing"),
        FooterNavigationConfig(button=Button("s", "Shortcut", target_profile_id="a", target_page_id="2")),
    ]
    assert footer_targets([enabled, disabled], configs) == (PageRef("a", "1"), PageRef("a", "2"))


def test_navigation_hints_cover_adjacent_home_and_footer_routes():
    slots = (None,) * 20
    home = Profile("h", "Home", (), pages=(
        Page("home", slots, "home", "home"),
        Page("health", slots, "health", "health"),
    ))
    work = Profile("w", "Work", (), pages=(
        Page("previous", slots, id="previous"),
        Page("current", slots, id="current"),
        Page("next", slots, id="next"),
    ))
    footer = (
        FooterNavigationConfig(target_profile_id="w", target_page_id="previous"),
        FooterNavigationConfig(button=Button("n", "Navigate", action_type="navigate",
                                             target_profile_id="w", target_page_id="next")),
    )
    targets = tuple(
        PrefetchTarget(
            Page("target", slots, id=reference.page_id), 0, 1, (),
            prepared=type("Prepared", (), {"key": key})(), reference=reference,
        )
        for reference, key in (
            (PageRef("h", "home"), "1" * 64),
            (PageRef("w", "previous"), "2" * 64),
            (PageRef("w", "next"), "3" * 64),
        )
    )
    assert footer_route_targets([home, work], footer) == (
        PageRef("w", "previous"), PageRef("w", "next"),
    )
    assert navigation_routes(
        [home, work], current=PageRef("w", "current"), configured_home=None,
        footer=footer, prepared_targets=targets, footer_revision="f" * 32,
    ) == (
        ("next", "-", "3" * 64),
        ("previous", "-", "2" * 64),
        ("home", "-", "1" * 64),
        ("footer0", "f" * 32, "2" * 64),
        ("footer1", "f" * 32, "3" * 64),
    )


def test_extended_hints_include_prepared_tile_and_page_menu_targets():
    slots = (None,) * 20
    navigate = Button("nav", "Navigate", action_type="navigate",
                      target_profile_id="w", target_page_id="second")
    invalid = Button("invalid", "Unavailable", action_type="navigate",
                     target_profile_id="missing", target_page_id="page")
    incomplete = Button("incomplete", "No target", action_type="navigate")
    current_slots = ("nav", "invalid", "incomplete") + (None,) * 17
    work = Profile("w", "Work", (), buttons=(navigate, invalid, incomplete), pages=(
        Page("current", current_slots, id="first"), Page("next", slots, id="second"),
    ))
    prepared = PrefetchTarget(
        work.pages[1], 1, 2, (), prepared=type("Prepared", (), {"key": "a" * 64})(),
        reference=PageRef("w", "second"),
    )
    arguments = dict(
        current=PageRef("w", "first"), configured_home=None,
        footer=(), prepared_targets=(prepared,), footer_revision=None,
    )
    assert navigation_routes([work], **arguments) == (("next", "-", "a" * 64),)
    assert navigation_routes([work], **arguments, extended_routes=True) == (
        ("next", "-", "a" * 64),
        ("tile0", "-", "a" * 64),
    )
    assert navigation_routes([work], **arguments, extended_routes=True, page_revision="e" * 32) == (
        ("next", "-", "a" * 64),
        ("tile0", "-", "a" * 64),
        ("page1", "e" * 32, "a" * 64),
    )


def test_extended_cache_selection_prioritizes_valid_tile_destinations():
    slots = (None,) * 20
    nav = Button("nav", "Navigate", action_type="navigate",
                 target_profile_id="z", target_page_id="target")
    invalid = Button("invalid", "Unavailable", action_type="navigate",
                     target_profile_id="", target_page_id="")
    work = Profile("w", "Work", (), buttons=(nav, invalid), pages=(
        Page("current", ("nav", "invalid") + (None,) * 18, id="first"),
        Page("next", slots, id="second"),
    ))
    other = Profile("z", "Other", (), pages=(Page("target", slots, id="target"),))
    args = dict(
        current=PageRef("w", "first"), configured_home=None, footer=(), active_profile="w",
        page_usage={}, profile_usage={}, buttons_for_page=lambda _profile, _index: (),
        now=1, capacity=3,
    )
    targets = adaptive_targets([work, other], **args, include_tile_navigation=True)
    assert [target.reference for target in targets] == [PageRef("w", "second"), PageRef("z", "target")]
