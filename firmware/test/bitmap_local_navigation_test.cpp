#include "../src/bitmap_local_navigation.hpp"

constexpr bool local_navigation_test()
{
    BitmapLocalNavigation navigation;
    if (navigation.target(0, 2, "next") != SIZE_MAX) return false;
    if (!navigation.set_mapping(1, 2, 4)) return false;
    if (navigation.target(0, 2, "next") != 1) return false;
    if (navigation.target(1, 1, "previous") != 0) return false;
    if (navigation.target(0, 0, "previous") != SIZE_MAX) return false;
    if (navigation.target(0, 2, "previous") != SIZE_MAX) return false;
    if (!navigation.set_mapping(3, 0, 4)) return false;
    if (navigation.target(0, 0, "previous") != SIZE_MAX) return false;
    if (navigation.set_mapping(1, 1, 4)) return false;
    if (navigation.set_mapping(0, 4, 4)) return false;
    return navigation.index(0) == 3 && navigation.index(1) == 0;
}

static_assert(local_navigation_test());
