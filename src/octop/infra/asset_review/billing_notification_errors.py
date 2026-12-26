"""Shared domain errors for the asset-review notification subsystem."""


class BillingNotificationWorkerIdentityConflict(RuntimeError):
    """Raised when a process no longer owns its logical worker identity."""
