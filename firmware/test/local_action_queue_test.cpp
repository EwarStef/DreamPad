#include "../src/local_action_queue.hpp"

constexpr bool local_actions_require_exact_confirmation()
{
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view transfer = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view other = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view footer = "dddddddddddddddddddddddddddddddd";
    constexpr std::string_view key = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    constexpr std::string_view other_key = "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff";
    LocalActionQueue queue;
    if (!queue.begin(session, transfer, key) || queue.begin(session, other, key)) return false;
    if (queue.enqueue(other, transfer, LocalActionQueue::Kind::tile, 0) != LocalActionQueue::Result::stale ||
        queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 20) != LocalActionQueue::Result::invalid ||
        queue.enqueue(session, transfer, LocalActionQueue::Kind::footer, 0) != LocalActionQueue::Result::invalid)
        return false;
    if (queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 3) != LocalActionQueue::Result::queued ||
        queue.enqueue(session, transfer, LocalActionQueue::Kind::footer, 1, footer) != LocalActionQueue::Result::queued)
        return false;
    if (queue.front() || queue.pop() || queue.confirm(other, transfer, key) ||
        queue.confirm(session, other, key) || queue.confirm(session, transfer, other_key) || queue.finish()) return false;
    if (!queue.confirm(session, transfer, key) || queue.confirm(session, transfer, key)) return false;
    if (!queue.front() || queue.front()->kind != LocalActionQueue::Kind::tile || queue.front()->slot != 3)
        return false;
    if (!queue.pop() || !queue.front() || queue.front()->kind != LocalActionQueue::Kind::footer ||
        std::string_view(queue.front()->footer_revision.data()) != footer) return false;
    if (queue.enqueue(session, transfer, LocalActionQueue::Kind::long_press, 19) != LocalActionQueue::Result::queued)
        return false;
    if (!queue.pop() || !queue.front() || queue.front()->kind != LocalActionQueue::Kind::long_press ||
        !queue.pop() || queue.front() || !queue.finish()) return false;
    return queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 0) ==
           LocalActionQueue::Result::not_pending;
}

constexpr bool local_actions_are_bounded_and_cancelled()
{
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view transfer = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view key = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    LocalActionQueue queue;
    if (queue.begin("bad", transfer, key) || queue.begin(session, transfer, "bad") ||
        !queue.begin(session, transfer, key)) return false;
    for (std::size_t i = 0; i < LocalActionQueue::capacity; ++i) {
        if (queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 0) != LocalActionQueue::Result::queued)
            return false;
    }
    if (queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 0) != LocalActionQueue::Result::full ||
        queue.cancel() != LocalActionQueue::capacity || queue.front()) return false;
    if (!queue.begin(session, transfer, key) || !queue.confirm(session, transfer, key)) return false;
    return queue.finish() && queue.cancel() == 0;
}

constexpr bool local_actions_reuse_drained_capacity_in_fifo_order()
{
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view transfer = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view key = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    constexpr std::string_view footer = "dddddddddddddddddddddddddddddddd";
    LocalActionQueue queue;
    if (!queue.begin(session, transfer, key)) return false;
    for (std::size_t i = 0; i < LocalActionQueue::capacity; ++i) {
        if (queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, i) != LocalActionQueue::Result::queued)
            return false;
    }
    if (!queue.confirm(session, transfer, key)) return false;
    for (std::size_t i = 0; i < 8; ++i) {
        if (!queue.front() || queue.front()->slot != i || !queue.pop()) return false;
    }
    if (queue.enqueue(session, transfer, LocalActionQueue::Kind::footer, 1, footer) !=
        LocalActionQueue::Result::queued) return false;
    for (std::size_t i = 0; i < 7; ++i) {
        if (queue.enqueue(session, transfer, LocalActionQueue::Kind::long_press, i) !=
            LocalActionQueue::Result::queued) return false;
    }
    if (queue.enqueue(session, transfer, LocalActionQueue::Kind::tile, 0) != LocalActionQueue::Result::full)
        return false;
    for (std::size_t i = 8; i < LocalActionQueue::capacity; ++i) {
        if (!queue.front() || queue.front()->kind != LocalActionQueue::Kind::tile ||
            queue.front()->slot != i || !queue.pop()) return false;
    }
    if (!queue.front() || queue.front()->kind != LocalActionQueue::Kind::footer ||
        std::string_view(queue.front()->footer_revision.data()) != footer || !queue.pop()) return false;
    for (std::size_t i = 0; i < 7; ++i) {
        if (!queue.front() || queue.front()->kind != LocalActionQueue::Kind::long_press ||
            queue.front()->slot != i || !queue.pop()) return false;
    }
    return queue.finish();
}

static_assert(local_actions_require_exact_confirmation());
static_assert(local_actions_are_bounded_and_cancelled());
static_assert(local_actions_reuse_drained_capacity_in_fifo_order());
