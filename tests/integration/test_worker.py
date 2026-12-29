import pytest
from arq.worker import get_kwargs

from app.bootstrap import Container
from app.worker import CriticalWorker, DefaultWorker


def test_workers_listen_on_separate_queues() -> None:
    assert CriticalWorker.queue_name == "arq:queue:critical"
    assert DefaultWorker.queue_name == "arq:queue:default"


@pytest.mark.parametrize("worker", [CriticalWorker, DefaultWorker])
def test_arq_receives_every_worker_setting(worker: type) -> None:
    kwargs = get_kwargs(worker)
    expected = {
        "queue_name",
        "redis_settings",
        "on_startup",
        "on_shutdown",
        "max_tries",
        "job_timeout",
    }
    assert expected <= set(kwargs)


async def test_every_cron_job_runs_against_the_real_services(bare_container: Container) -> None:
    ctx = {"container": bare_container, "job_try": 1}
    for worker in (CriticalWorker, DefaultWorker):
        for job in worker.cron_jobs:
            await job.coroutine(ctx)
