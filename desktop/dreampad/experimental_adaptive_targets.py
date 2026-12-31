"""Prepare ranked prefetch targets without starting a device transfer."""

from collections.abc import Callable, Iterable

from dreampad.adaptive_cache import PageRef, Usage, home_targets, select_pages
from dreampad.app import FooterNavigationConfig
from dreampad.profiles import Button, Profile, is_home_page
from .prefetch_scheduler import PrefetchTarget


def footer_targets(
    profiles: Iterable[Profile], configs: Iterable[FooterNavigationConfig],
) -> tuple[PageRef, ...]:
    available = {
        PageRef(profile.id, page.id)
        for profile in profiles if profile.enabled
        for page in profile.pages
    }
    targets = []
    for config in configs:
        if config.button is None:
            profile_id, page_id = config.target_profile_id, config.target_page_id
        elif config.button.action_type == "navigate":
            profile_id, page_id = config.button.target_profile_id, config.button.target_page_id
        else:
            continue
        if not profile_id or not page_id:
            continue
        target = PageRef(profile_id, page_id)
        if target in available and target not in targets:
            targets.append(target)
    return tuple(targets)


def footer_route_targets(
    profiles: Iterable[Profile], configs: Iterable[FooterNavigationConfig],
) -> tuple[PageRef | None, PageRef | None]:
    available = {
        PageRef(profile.id, page.id)
        for profile in profiles if profile.enabled
        for page in profile.pages
    }
    targets: list[PageRef | None] = []
    for config in configs:
        if config.button is None:
            profile_id, page_id = config.target_profile_id, config.target_page_id
        elif config.button.action_type == "navigate":
            profile_id, page_id = config.button.target_profile_id, config.button.target_page_id
        else:
            profile_id, page_id = "", ""
        target = PageRef(profile_id, page_id) if profile_id and page_id else None
        targets.append(target if target in available else None)
    return (targets[0], targets[1]) if len(targets) == 2 else (None, None)


def navigation_route_targets(
    profiles: Iterable[Profile], *, current: PageRef, configured_home: PageRef | None,
    footer: Iterable[FooterNavigationConfig],
    footer_revision: str | None, extended_routes: bool = False, page_revision: str | None = None,
) -> tuple[tuple[str, str, PageRef], ...]:
    profiles = tuple(profiles)
    footer = tuple(footer)
    indexed = {
        PageRef(profile.id, page.id): (profile, index)
        for profile in profiles if profile.enabled
        for index, page in enumerate(profile.pages)
    }
    route_targets: list[tuple[str, PageRef]] = []
    current_entry = indexed.get(current)
    if current_entry is not None:
        profile, index = current_entry
        if index + 1 < len(profile.pages):
            route_targets.append(("next", PageRef(profile.id, profile.pages[index + 1].id)))
        if index > 0:
            route_targets.append(("previous", PageRef(profile.id, profile.pages[index - 1].id)))
    home, _ = home_targets(tuple(profile for profile in profiles if profile.enabled), configured_home)
    if home is not None:
        route_targets.append(("home", home))
    if footer_revision is not None:
        route_targets.extend(
            (f"footer{slot}", target)
            for slot, target in enumerate(footer_route_targets(profiles, footer))
            if target is not None
        )
    if extended_routes and current_entry is not None:
        profile, index = current_entry
        buttons = {button.id: button for button in profile.buttons}
        for slot, button_id in enumerate(profile.pages[index].slots):
            button = buttons.get(button_id)
            if (button is not None and button.action_type == "navigate"
                    and button.target_profile_id and button.target_page_id):
                target = PageRef(button.target_profile_id, button.target_page_id)
                if target in indexed:
                    route_targets.append((f"tile{slot}", target))
        if page_revision is not None:
            route_targets.extend(
                (f"page{page_index}", PageRef(profile.id, page.id))
                for page_index, page in enumerate(profile.pages[:10000])
            )
    return tuple(
        (action, (footer_revision if action.startswith("footer")
                  else page_revision if action.startswith("page") else "-") or "-", target)
        for action, target in route_targets
    )


def navigation_routes(
    profiles: Iterable[Profile], *, current: PageRef, configured_home: PageRef | None,
    footer: Iterable[FooterNavigationConfig], prepared_targets: Iterable[PrefetchTarget],
    footer_revision: str | None, extended_routes: bool = False, page_revision: str | None = None,
) -> tuple[tuple[str, str, str], ...]:
    prepared = {
        target.reference: target.prepared.key
        for target in prepared_targets
        if target.reference is not None and target.prepared is not None
    }
    candidates = navigation_route_targets(
        profiles, current=current, configured_home=configured_home, footer=footer,
        footer_revision=footer_revision, extended_routes=extended_routes, page_revision=page_revision,
    )
    routes = [(action, context, prepared[target]) for action, context, target in candidates if target in prepared]
    return tuple(routes[:37] if extended_routes else routes)


def adaptive_targets(
    profiles: Iterable[Profile], *, current: PageRef, configured_home: PageRef | None,
    footer: Iterable[PageRef], active_profile: str,
    page_usage: dict[PageRef, Usage], profile_usage: dict[str, Usage],
    buttons_for_page: Callable[[Profile, int], tuple[Button, ...]], now: float,
    capacity: int = 12, include_tile_navigation: bool = False, prioritize_footer: bool = False,
) -> tuple[PrefetchTarget, ...]:
    profiles = tuple(profile for profile in profiles if profile.enabled)
    footer = tuple(footer)
    indexed = {
        PageRef(profile.id, page.id): (profile, index)
        for profile in profiles
        for index, page in enumerate(profile.pages)
    }
    home, right = home_targets(profiles, configured_home)
    current_entry = indexed.get(current)
    navigation = []
    if current_entry is not None:
        profile, index = current_entry
        if index + 1 < len(profile.pages):
            navigation.append(PageRef(profile.id, profile.pages[index + 1].id))
        if index > 0:
            navigation.append(PageRef(profile.id, profile.pages[index - 1].id))
        if include_tile_navigation:
            buttons = {button.id: button for button in profile.buttons}
            for button_id in profile.pages[index].slots:
                button = buttons.get(button_id)
                if (button is not None and button.action_type == "navigate"
                        and button.target_profile_id and button.target_page_id):
                    target = PageRef(button.target_profile_id, button.target_page_id)
                    if target in indexed:
                        navigation.append(target)
    selected = select_pages(
        indexed, current=current, home=home, home_right=right, footer=footer,
        active_profile=active_profile, navigation=navigation,
        page_usage=page_usage, profile_usage=profile_usage,
        now=now, capacity=capacity,
    )
    if prioritize_footer:
        selected_set = set(selected)
        selected = tuple(dict.fromkeys((*(ref for ref in footer if ref in selected_set), *selected)))
    targets = []
    for reference in selected:
        if reference == current:
            continue
        profile, index = indexed[reference]
        targets.append(PrefetchTarget(
            profile.pages[index], index, len(profile.pages), buttons_for_page(profile, index),
            is_home_page(profile, index), reference=reference,
        ))
    return tuple(targets)
