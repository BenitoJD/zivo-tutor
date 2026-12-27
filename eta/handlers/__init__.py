"""ETA job handlers bundle.

Workers import ``eta.handlers.cpu`` or ``eta.handlers.io`` directly so each
pool only loads handlers for its own workload. API/web processes import this
package to register all handlers for ``submit_job`` / ``submit_dag``.
"""
from eta.handlers import cpu as _cpu  # noqa: F401
from eta.handlers import io as _io  # noqa: F401
