import pytest

from dreampad.experimental_pin_transaction import PinProgress, PinTransaction

NONCE, TRANSFER, DISPLAYED = "a" * 32, "b" * 32, "c" * 32


def acknowledgement(command, sequence, nonce=NONCE, transfer=TRANSFER):
    return f"DREAMPAD/1 CACHE_PIN_{command} {nonce} {transfer} {sequence}".encode()


def test_transaction_advances_only_on_matching_acknowledgements():
    transaction = PinTransaction(NONCE, TRANSFER, DISPLAYED, 1, ["0" * 64, "f" * 64])
    assert b"CACHE_PIN_BEGIN" in transaction.first_frame
    assert transaction.accept(acknowledgement("NEXT", 0, nonce="d" * 32)) is None
    first = transaction.accept(acknowledgement("NEXT", 0))
    assert first is not None and first.next_frame is not None and b"CACHE_PIN_KEY" in first.next_frame
    assert transaction.accept(acknowledgement("NEXT", 0)) is None
    second = transaction.accept(acknowledgement("NEXT", 1))
    assert second is not None and second.next_frame is not None and b"CACHE_PIN_KEY" in second.next_frame
    commit = transaction.accept(acknowledgement("NEXT", 2))
    assert commit is not None and commit.next_frame is not None and b"CACHE_PIN_COMMIT" in commit.next_frame
    assert transaction.accept(acknowledgement("NEXT", 2)) is None
    assert transaction.accept(acknowledgement("OK", 2)) == PinProgress(True, None)
    assert transaction.accept(acknowledgement("OK", 2)) is None


def test_transaction_rejects_out_of_order_ack_and_cannot_continue():
    transaction = PinTransaction(NONCE, TRANSFER, DISPLAYED, 1, ["0" * 64])
    with pytest.raises(ValueError, match="Out-of-order"):
        transaction.accept(acknowledgement("OK", 1))
    assert not transaction.active
    assert transaction.accept(acknowledgement("NEXT", 0)) is None


def test_cancel_and_device_error_never_complete_transaction():
    transaction = PinTransaction(NONCE, TRANSFER, DISPLAYED, 1, [])
    transaction.cancel()
    assert transaction.accept(acknowledgement("OK", 0)) is None
    transaction = PinTransaction(NONCE, TRANSFER, DISPLAYED, 2, [])
    with pytest.raises(RuntimeError, match="rejected"):
        transaction.accept(f"DREAMPAD/1 CACHE_PIN_ERROR {NONCE} invalid-transaction".encode())
    assert not transaction.active
