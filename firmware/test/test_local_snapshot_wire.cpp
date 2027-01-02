#include "local_page_hash.hpp"
#include "local_snapshot_wire.hpp"

#include <iostream>
#include <memory>
#include <string>
#include <vector>

int main(int argc, char** argv)
{
    if (argc != 2 && argc != 3) return 2;
    std::vector<uint8_t> scratch(ProfilePageProtocol::icon_bytes);
    std::vector<uint8_t> incoming(local_page_manifest::max_bytes);
    auto store = std::make_unique<local_snapshot_store::Store<LocalPageHash>>(
        argv[1], scratch.data(), scratch.size(), nullptr, 0);
    local_snapshot_sync::Session<local_snapshot_store::Store<LocalPageHash>, LocalPageHash>
        session(*store, incoming.data(), incoming.size());
    std::unique_ptr<local_pending_journal::Journal> journal;
    std::vector<uint8_t> plan;
    if (argc == 3) {
        if (std::string_view(argv[2]) != "--journal") return 2;
        journal = std::make_unique<local_pending_journal::Journal>(argv[1]);
        plan.resize(local_pending_manifest::max_bytes);
        if (!session.enable_journal(*journal, plan.data(), plan.size())) return 2;
    }
    if (!session.reset("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")) return 2;
    std::string line;
    while (std::getline(std::cin, line)) {
        const auto reply = local_snapshot_wire::consume(session, line);
        if (!reply.handled || !reply.replyable) {
            std::cout << "INVALID\n" << std::flush;
            continue;
        }
        using local_snapshot_sync::Status;
        const char* status = "ERROR";
        switch (reply.status) {
            case Status::ready: status = "READY"; break;
            case Status::present: status = "PRESENT"; break;
            case Status::missing: status = "MISSING"; break;
            case Status::invalid: status = "INVALID"; break;
            case Status::io_error: status = "IO_ERROR"; break;
            case Status::no_space: status = "NO_SPACE"; break;
            case Status::session_error: status = "SESSION_ERROR"; break;
            case Status::busy: status = "BUSY"; break;
            case Status::order_error: status = "ORDER_ERROR"; break;
            case Status::stored: status = "STORED"; break;
            case Status::published: status = "PUBLISHED"; break;
            case Status::clear: status = "CLEAR"; break;
            case Status::pending: status = "PENDING"; break;
        }
        std::cout << "DREAMPAD/1 SNAP_RESULT " << reply.nonce << ' ' << reply.transaction << ' '
                  << status << ' ' << reply.position << ' ' << reply.generation;
        if (reply.status == Status::pending) std::cout << ' ' << reply.pending_revision.data();
        std::cout << '\n' << std::flush;
    }
}
