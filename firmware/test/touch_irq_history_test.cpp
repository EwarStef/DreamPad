#include "../src/touch_irq_history.hpp"

constexpr bool touch_irq_history_retains_latest_in_order()
{
    touch_irq_diagnostic::History<2> history;
    if (history.count() != 0 || history.overwritten() != 0) return false;
    history.push(100);
    history.push(200);
    if (history.count() != 2 || history.sequence() != 2 ||
        history.at(0).sequence != 1 || history.at(0).time_us32 != 100 ||
        history.at(1).sequence != 2 || history.at(1).time_us32 != 200) return false;
    history.push(300);
    return history.count() == 2 && history.sequence() == 3 && history.overwritten() == 1 &&
           history.at(0).sequence == 2 && history.at(0).time_us32 == 200 &&
           history.at(1).sequence == 3 && history.at(1).time_us32 == 300;
}

static_assert(touch_irq_history_retains_latest_in_order());
