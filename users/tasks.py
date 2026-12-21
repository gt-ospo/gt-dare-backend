"""Background delivery entrypoints for signup review."""

from users.services.access_request_service import deliver


def deliver_access_request(delivery_id):
    try:
        return deliver(delivery_id)
    except Exception:
        # RQ records the exception. Leave an interrupted claim for stale retry
        # without putting raw mail transport details in the failed job.
        raise RuntimeError(
            f"Access request delivery {delivery_id} interrupted"
        ) from None
