"""Authentication and authorization for ceq-api.

Two principal shapes reach the routers:

- ``get_current_user`` — a **human** Janua user (authorization_code grant).
  Service credentials are rejected with 403 here.
- ``get_optional_user`` — the human user when the request carries a verified
  token, otherwise ``None``. For public endpoints; it never rejects a request.
- ``get_service_or_user`` — a human user **or** a Janua service principal
  (``client_credentials`` grant, machine-to-machine). Used by the render, jobs
  and template surfaces so batch drivers can run without a browser session.
- ``get_worker_principal`` — a machine principal **only**, and only one holding
  the dedicated worker scope (``ceq:worker``). Backs ``/v1/worker/*``, the GPU
  job-lease surface. Humans are 403 here, and a ``ceq:render`` token is 403 too:
  submitting work and executing work are separate capabilities.
- ``get_brand_kit_sync_principal`` — a machine principal **only**: the named
  client that copies tenant zero's brand kits from the registry, with the scope
  ``ceq:brand-kit-sync`` and tenant zero's organisation. Backs one route,
  ``POST /v1/brand-kits/sync``.

See ``ceq_api.auth.janua`` for the accepted claim shape.
"""

from ceq_api.auth.janua import (
    JanuaUser,
    get_brand_kit_sync_principal,
    get_current_user,
    get_optional_user,
    get_service_or_user,
    get_worker_principal,
    require_admin,
    require_auth,
    service_principal_id,
)

__all__ = [
    "JanuaUser",
    "get_brand_kit_sync_principal",
    "get_current_user",
    "get_optional_user",
    "get_service_or_user",
    "get_worker_principal",
    "require_admin",
    "require_auth",
    "service_principal_id",
]
