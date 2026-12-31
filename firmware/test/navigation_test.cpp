#include "../src/navigation.hpp"

constexpr bool navigation_boundaries()
{
    Navigation<100> navigation;
    if (navigation.current() != 0 || navigation.previous()) {
        return false;
    }
    for (unsigned int i = 1; i < 100; ++i) {
        if (!navigation.next() || navigation.current() != i) {
            return false;
        }
    }
    return !navigation.next() && navigation.current() == 99 &&
           navigation.previous() && navigation.current() == 98;
}

static_assert(navigation_boundaries());
