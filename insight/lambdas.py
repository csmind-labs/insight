"""AWS Lambda entry points."""
from mangum import Mangum

from insight import config, ingest, local, snapshot
from insight.api import active, app

_web = Mangum(app, lifespan="off")
if config.on_lambda() and config.local_planner():
    local.start()          # while Lambda is still starting the function, which it does at full speed


def api(event, context):
    """A web request, or the five-minute timer that keeps the trained planner in memory."""
    if event.get("warm") is not True:
        return _web(event, context)
    active()
    if config.local_planner():
        local.wait(25)
    return {"warm": True}


def load(event, context):
    """Runs when a batch manifest lands in S3, and on a daily schedule as a safety net.

    Two overlapping runs cannot lose data: the second one fails its conditional
    pointer write, raises Conflict and is retried on top of the first.
    """
    reports = ingest.ingest(snapshot.store())
    return [{"batch": r["batch"], "version": r["version"]} for r in reports]
