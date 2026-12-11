from functools import partial
import logging

from core.services.document_embedding_profiles import GRANITE
from core.storage.availability import ensure_storage_available
from django.db import DatabaseError, transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .models import File, VectorIndexAttempt
from .services.spin_index_deletion import (
    SpinIndexBusyError,
    assert_spin_file_quiescent,
    purge_spin_file_generations,
)
from .tasks import delete_file_vectors, delete_sandbox_copies


logger = logging.getLogger(__name__)


def _enqueue_cleanup(
    file_id: int,
    vector_user_id: int | None,
    granite_targets: list[tuple[str, int | None]],
    copies: list[dict[str, str]],
    sandbox_user_id: int | None,
) -> None:
    # Attempt both cleanup types for this file; broker failures still propagate.
    try:
        if granite_targets:
            delete_file_vectors.delay(file_id, vector_user_id, granite_targets)
    finally:
        if copies:
            try:
                delete_sandbox_copies.delay(copies, sandbox_user_id)
            except Exception:
                # Do not let the added sandbox task suppress a GT queue error
                # or prevent later callbacks. Failed scheduling needs retry.
                logger.exception("Could not schedule sandbox copy cleanup for file %s", file_id)


@receiver(pre_delete, sender=File)
def delete_file_embeddings(sender, instance, **kwargs):
    """Snapshot cleanup identities before any irreversible external purge."""
    ensure_storage_available(instance)
    using = kwargs["using"]
    try:
        current = (
            File._base_manager.using(using)
            .select_for_update(nowait=instance.embedding_model != GRANITE)
            .filter(pk=instance.pk)
            .first()
        )
    except DatabaseError as exc:
        if instance.embedding_model == GRANITE:
            raise
        raise SpinIndexBusyError(
            "This document is still processing. Please wait for it to finish before deleting it."
        ) from exc
    if current is not None:
        ensure_storage_available(current)
    # Keep the lazy import used upstream: code_sandbox has provider dependencies.
    from core.services.code_sandbox import provider_copies

    copies = provider_copies(instance.pk, using)
    if current is None or not current.user_id:
        if copies:
            transaction.on_commit(
                partial(
                    _enqueue_cleanup, instance.pk, None, [], copies, instance.user_id
                ),
                using=using,
            )
        return
    attempts = list(
        VectorIndexAttempt.objects.using(using)
        .filter(file_id=current.pk)
        .values_list("generation", "backend", "embedding_model")
    )
    attempts.append(
        (current.vector_index_key, current.vector_db_source, current.embedding_model)
    )
    targets = [
        (key, backend) if model == GRANITE else (key, backend, model)
        for key, backend, model in attempts
    ]
    targets = list(dict.fromkeys(targets))
    # Retire older staged generations first. If cleanup stops partway
    # through, this gives the currently searchable generation the best
    # chance of remaining available until the final deletion.
    active_target = (
        (current.vector_index_key, current.vector_db_source)
        if current.embedding_model == GRANITE
        else (
            current.vector_index_key,
            current.vector_db_source,
            current.embedding_model,
        )
    )
    if active_target in targets:
        targets.remove(active_target)
        targets.append(active_target)
    spin_targets = [target for target in targets if len(target) == 3]
    if spin_targets:
        assert_spin_file_quiescent(current)
        purge_spin_file_generations(current.user_id, spin_targets)
    granite_targets = [target for target in targets if len(target) == 2]
    if granite_targets or copies:
        transaction.on_commit(
            partial(
                _enqueue_cleanup,
                current.pk,
                current.user_id,
                granite_targets,
                copies,
                instance.user_id,
            ),
            using=using,
        )
