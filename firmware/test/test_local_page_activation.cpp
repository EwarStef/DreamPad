#include "local_page_activation.hpp"
#include "local_activation_wire.hpp"

#include <cassert>

int main()
{
    using namespace local_page_activation;
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view next_nonce = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view next_revision = "dddddddddddddddddddddddddddddddd";
    std::string_view disarm_session;
    assert(local_activation_wire::disarm_request(
        "DREAMPAD/1 LOCAL_DISARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        next_nonce, disarm_session) && disarm_session == nonce);
    assert(!local_activation_wire::disarm_request(
        "DREAMPAD/1 LOCAL_DISARM aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        next_nonce, disarm_session));
    assert(!local_activation_wire::disarm_request(
        "DREAMPAD/1 LOCAL_DISARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa extra",
        next_nonce, disarm_session));
    local_activation_wire::ArmRequest arm{};
    assert(local_activation_wire::arm_request(
        "DREAMPAD/1 LOCAL_ARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 3 2 434144 dddddddddddddddddddddddddddddddd",
        next_nonce, arm));
    assert(arm.profile.view() == "CAD" && arm.generation == 7 &&
           arm.profile_ordinal == 3 && arm.page_count == 2);
    assert(!local_activation_wire::arm_request(
        "DREAMPAD/1 LOCAL_ARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 4096 2 434144 dddddddddddddddddddddddddddddddd",
        next_nonce, arm));
    assert(!local_activation_wire::arm_request(
        "DREAMPAD/1 LOCAL_ARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 3 2 43414x dddddddddddddddddddddddddddddddd",
        next_nonce, arm));
    assert(!local_activation_wire::arm_request(
        "DREAMPAD/1 LOCAL_ARM cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 3 2 434144 dddddddddddddddddddddddddddddddd extra",
        next_nonce, arm));
    local_activation_wire::PrefetchPlan plan{};
    constexpr std::string_view valid_plan =
        "DREAMPAD/1 LOCAL_PLAN cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 dddddddddddddddddddddddddddddddd eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee 2 3:1 4:0";
    assert(local_activation_wire::prefetch_plan(valid_plan, next_nonce, plan));
    assert(plan.generation == 7 && plan.count == 2 && plan.targets[0].profile_ordinal == 3 &&
           plan.targets[0].page_index == 1 && plan.targets[1].profile_ordinal == 4);
    assert(!local_activation_wire::prefetch_plan(valid_plan, nonce, plan));
    assert(!local_activation_wire::prefetch_plan(
        "DREAMPAD/1 LOCAL_PLAN cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 dddddddddddddddddddddddddddddddd eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee 2 3:1 3:1",
        next_nonce, plan));
    assert(!local_activation_wire::prefetch_plan(
        "DREAMPAD/1 LOCAL_PLAN cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 dddddddddddddddddddddddddddddddd eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee 1 3:10000",
        next_nonce, plan));
    assert(!local_activation_wire::prefetch_plan(
        "DREAMPAD/1 LOCAL_PLAN cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 7 dddddddddddddddddddddddddddddddd eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee 1 3:1 extra",
        next_nonce, plan));
    Coordinator state;
    assert(state.connect("00000000000000000000000000000000") == Result::invalid);
    assert(state.connect(nonce) == Result::ok);
    assert(state.authorize(nonce, revision, 1, "profile", 4096) == Result::invalid);
    assert(state.authorize(nonce, revision, 1, "profile", 3) == Result::ok);
    std::array<char, 32> transfer{};
    assert(state.next_transfer(nonce, revision, 1, "profile", "first", 10000, transfer) == Result::stale);
    assert(state.next_transfer(nonce, revision, 1, "profile", "first", 5, transfer) == Result::ok);
    assert(state.presented(nonce, revision, 1, "profile", "first", 5) == Result::ok);
    assert(!state.actions_allowed(nonce, revision, 1, "profile", 1));
    assert(state.presented(nonce, revision, 1, "profile", "second", 6) == Result::ok);
    assert(state.pending()->sequence == 1 && state.pending()->page.view() == "first");
    assert(state.pending()->transfer == transfer);
    assert(std::string_view(state.pending()->transfer.data(), 32) == "aaaaaaaaaaaaaaaa0000000000000001");
    std::array<char, 256> frame{};
    std::size_t frame_size = 0;
    assert(local_activation_wire::event_frame(*state.pending(), next_nonce, frame, frame_size));
    assert(std::string_view(frame.data(), frame_size) ==
        "DREAMPAD/1 LOCAL_PAGE cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 1 aaaaaaaaaaaaaaaa0000000000000001 3 5\n");
    assert(local_activation_wire::acknowledge(state,
        "DREAMPAD/1 LOCAL_ACK aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1",
        next_nonce) == Result::stale);
    assert(local_activation_wire::acknowledge(state,
        "DREAMPAD/1 LOCAL_ACK cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 01",
        next_nonce) == Result::invalid);
    assert(state.acknowledge(nonce, 2) == Result::stale);
    assert(local_activation_wire::acknowledge(state,
        "DREAMPAD/1 LOCAL_ACK cccccccccccccccccccccccccccccccc aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1",
        next_nonce) == Result::ok);
    assert(state.pending()->profile_ordinal == 3 && state.pending()->page_index == 6);
    assert(local_activation_wire::event_frame(*state.pending(), next_nonce, frame, frame_size));
    assert(std::string_view(frame.data(), frame_size).ends_with(" 3 6\n"));
    assert(!state.actions_allowed(nonce, revision, 1, "profile", 1));
    assert(state.acknowledge(nonce, 2) == Result::ok);
    assert(state.actions_allowed(nonce, revision, 1, "profile", 2));
    assert(!state.actions_allowed(nonce, revision, 1, "other", 2));
    assert(state.acknowledge(nonce, 2) == Result::stale);

    assert(state.authorize(nonce, next_revision, 2, "other", 2) == Result::ok);
    assert(!state.actions_allowed(nonce, revision, 1, "profile", 2));
    assert(state.presented(nonce, revision, 1, "profile", "first", 0) == Result::stale);
    assert(state.presented(nonce, next_revision, 2, "other", "new", 0) == Result::ok);
    assert(state.acknowledge(nonce, 3) == Result::ok);
    assert(state.actions_allowed(nonce, next_revision, 2, "other", 3));
    assert(state.presented(nonce, next_revision, 2, "other", "pending", 1) == Result::ok);
    assert(state.authorize(nonce, revision, 3, "profile", 3) == Result::busy);
    assert(!state.actions_allowed(nonce, next_revision, 2, "other", 4));
    assert(state.presented(nonce, revision, 3, "profile", "after-switch", 2) == Result::stale);
    assert(state.acknowledge(nonce, 4) == Result::ok);
    assert(state.authorize(nonce, revision, 3, "profile", 3) == Result::ok);
    assert(state.presented(nonce, revision, 3, "profile", "after-switch", 2) == Result::ok);
    assert(!state.actions_allowed(nonce, revision, 3, "profile", 5));
    assert(state.acknowledge(nonce, 5) == Result::ok);
    assert(state.actions_allowed(nonce, revision, 3, "profile", 5));
    assert(state.authorize(nonce, "bad", 2, "other", 2) == Result::invalid);
    assert(!state.actions_allowed(nonce, revision, 3, "profile", 5));
    state.disconnect();
    assert(!state.actions_allowed(nonce, next_revision, 2, "other", 3));
    assert(state.connect(nonce) == Result::invalid);

    assert(state.connect(next_nonce) == Result::ok);
    assert(state.authorize(next_nonce, revision, 1, "profile", 3) == Result::ok);
    for (std::size_t i = 0; i < queue_capacity; ++i)
        assert(state.presented(next_nonce, revision, 1, "profile", "page", i) == Result::ok);
    assert(state.can_present(next_nonce, revision, 1, "profile", "page", 0) == Result::full);
    for (std::size_t i = 0; i < queue_capacity; ++i)
        assert(state.acknowledge(next_nonce, i + 1) == Result::ok);
    assert(!state.actions_allowed(next_nonce, revision, 1, "profile", queue_capacity));
    assert(state.authorize(next_nonce, revision, 1, "profile", 3) == Result::invalid);

    Coordinator reconnect;
    assert(reconnect.connect(nonce) == Result::ok);
    assert(reconnect.authorize(nonce, revision, 1, "profile", 3) == Result::ok);
    assert(reconnect.presented(nonce, revision, 1, "profile", "page", 5) == Result::ok);
    assert(reconnect.connect(next_nonce) == Result::busy);
    assert(reconnect.pending() && reconnect.pending()->sequence == 1);
    assert(!reconnect.actions_allowed(nonce, revision, 1, "profile", 1));
    assert(reconnect.acknowledge(nonce, 1) == Result::ok);
    assert(!reconnect.actions_allowed(nonce, revision, 1, "profile", 1));
    assert(reconnect.connect(next_nonce) == Result::ok);
}
