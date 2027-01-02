#include "../src/buffered_touch.hpp"
#include <cassert>

int main()
{
    using namespace buffered_touch;
    Buffer<3> q;
    Sample press{}, release{}, result{};
    press.count = 1;
    press.x = 23;
    assert(q.push(press));
    assert(q.push(release));
    assert(q.pop(result) && result.count == 1 && result.x == 23);
    assert(q.pop(result) && result.count == 0 && !result.cancel);
    assert(!q.pop(result));

    assert(q.push(press));
    changing_view();
    frame_presented();
    release.view_id = view.load();
    assert(q.push(release));
    assert(q.pop(result) && result.view_id != view.load());
    assert(q.pop(result) && result.view_id != view.load());

    assert(q.push(press) && q.push(release) && q.push(press));
    assert(q.push(press) && q.overflows == 1);
    assert(q.pop(result) && result.cancel && !q.pending());
    assert(!q.push(press) && !q.push(release));
    assert(q.push(press) && q.push(release));
}
