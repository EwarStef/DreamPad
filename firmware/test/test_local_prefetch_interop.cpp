#include "local_activation_wire.hpp"

#include <iostream>
#include <string>

int main()
{
    std::string nonce;
    std::string line;
    if (!std::getline(std::cin, nonce) || !std::getline(std::cin, line)) return 1;
    local_activation_wire::PrefetchPlan plan{};
    if (!local_activation_wire::prefetch_plan(line, nonce, plan)) return 2;
    std::cout << std::string_view(plan.plan_id.data(), plan.plan_id.size()) << ' ' << plan.count;
    for (std::size_t i = 0; i < plan.count; ++i)
        std::cout << ' ' << plan.targets[i].profile_ordinal << ':' << plan.targets[i].page_index;
    std::cout << '\n';
}
