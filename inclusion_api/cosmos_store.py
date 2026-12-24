"""Write each patient's answer to the Cosmos DB container DocumentRequests (one document per patient).

Off unless INCLUSION_API_COSMOS_ENDPOINT is set. The container must already exist; it is never created here.

    INCLUSION_API_COSMOS_ENDPOINT        https://<account>.documents.azure.com:443/
    INCLUSION_API_COSMOS_DATABASE        default RemoteDownload
    INCLUSION_API_COSMOS_CONTAINER       default DocumentRequests
    INCLUSION_API_COSMOS_PARTITION_KEY   the container's partition key path, default /requestId
    INCLUSION_API_COSMOS_IS_LOCAL        true (default): az login on a laptop or VM wins over the VM's own identity;
                                         false: the user-assigned managed identity below (AKS)
    INCLUSION_API_COSMOS_MANAGED_IDENTITY_CLIENT_ID   needed when IS_LOCAL is false
    INCLUSION_API_COSMOS_KEY             optional account key; empty means Azure AD (the identity needs
                                         Cosmos DB Built-in Data Contributor on the account or container)

The connection comes from CommonFrameworks_Wrappers' native_python.cosmos_connection when it is on PYTHONPATH,
else from the same pattern here (Gateway mode, connection_timeout). Writes are upserts with a fixed id per
patient request ID, so a retry or a second run replaces the document instead of adding one.
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable

log = logging.getLogger("inclusion_api.cosmos")

PREFIX = "INCLUSION_API_COSMOS_"
RETRY_STATUS = {408, 429, 503}
BAD_ID = re.compile(r"[/\\?#]")   # characters Cosmos does not allow in an id
DOC_TYPE = "inclusion_exclusion"


class CosmosConfigError(ValueError):
    pass


def _env(name: str, default: str = "") -> str:
    return os.environ.get(PREFIX + name, default).strip()


def _connect(endpoint: str, database: str, container: str, *, key: str, is_local: bool, mi_client_id: str) -> Any:
    if not key:
        try:
            from native_python.cosmos_connection import create_client, get_container
        except ImportError:
            pass
        else:
            client = create_client(endpoint, is_local=is_local, managed_identity_client_id=mi_client_id or None)
            return get_container(client, database, container)
    from azure.cosmos import CosmosClient

    if key:
        credential: Any = key
    elif is_local:
        from azure.identity import DefaultAzureCredential
        credential = DefaultAzureCredential(exclude_managed_identity_credential=True)
    else:
        from azure.identity import ManagedIdentityCredential
        credential = ManagedIdentityCredential(client_id=mi_client_id)
    # connection_timeout is in seconds; the SDK's request_timeout is read as milliseconds, so it is not set
    client = CosmosClient(endpoint, credential=credential, connection_mode="Gateway", connection_timeout=30)
    return client.get_database_client(database).get_container_client(container)


class DocumentRequests:
    """The container and its partition key path. container is anything with upsert_item(body), or a function
    returning it: the SDK client calls Azure when it is built, so that waits for the first write."""

    def __init__(self, container: Any, partition_key: str, name: str, sleep: Callable[[float], None] = time.sleep):
        if not partition_key.startswith("/") or partition_key == "/":
            raise CosmosConfigError(f"{PREFIX}PARTITION_KEY: a path such as /requestId, not {partition_key!r}")
        self._container, self.partition_key, self.name, self._sleep = container, partition_key, name, sleep

    @property
    def container(self) -> Any:
        if callable(self._container) and not hasattr(self._container, "upsert_item"):
            self._container = self._container()
        return self._container

    @classmethod
    def from_env(cls) -> "DocumentRequests | None":
        endpoint = _env("ENDPOINT")
        if not endpoint:
            return None
        is_local = _env("IS_LOCAL", "true").lower() not in ("false", "0", "no")
        mi_client_id = _env("MANAGED_IDENTITY_CLIENT_ID") or os.environ.get("MANAGED_IDENTITY_CLIENT_ID", "").strip()
        key = _env("KEY")
        if not (is_local or key or mi_client_id):
            raise CosmosConfigError(f"{PREFIX}IS_LOCAL=false needs {PREFIX}MANAGED_IDENTITY_CLIENT_ID")
        database, name = _env("DATABASE", "RemoteDownload"), _env("CONTAINER", "DocumentRequests")
        return cls(lambda: _connect(endpoint, database, name, key=key, is_local=is_local, mi_client_id=mi_client_id),
                   _env("PARTITION_KEY", "/requestId"), name)

    def _with_partition_key(self, doc: dict[str, Any]) -> dict[str, Any]:
        """The partition key property set, from requestId when the document has no field of that name."""
        *parents, last = self.partition_key.strip("/").split("/")
        node = doc
        for part in parents:
            node = node.setdefault(part, {})
        if node.get(last) in (None, ""):
            node[last] = doc["requestId"]
        return doc

    def _upsert(self, doc: dict[str, Any], attempts: int = 4) -> None:
        for attempt in range(attempts):
            try:
                self.container.upsert_item(doc)
                return
            except Exception as e:   # azure.cosmos.exceptions.CosmosHttpResponseError, without importing the SDK
                if getattr(e, "status_code", None) not in RETRY_STATUS or attempt == attempts - 1:
                    raise
                self._sleep(min(8.0, 0.5 * 2 ** attempt))

    def write(self, docs: list[dict[str, Any]]) -> tuple[list[str], str | None]:
        """Upsert each document; the ids written and the first error, if any."""
        written: list[str] = []
        for doc in docs:
            try:
                self._upsert(self._with_partition_key(doc))
            except Exception as e:
                status = getattr(e, "status_code", None)
                log.warning("cosmos %s: upsert failed: %s%s", self.name, type(e).__name__, f" {status}" if status else "")
                return written, f"{type(e).__name__}{f' {status}' if status else ''}: could not write to {self.name}"
            written.append(doc["id"])
        return written, None


def document_id(patient_request_id: str) -> str:
    return BAD_ID.sub("-", patient_request_id)


def documents(req: Any, response: Any, patients: list[Any]) -> list[dict[str, Any]]:
    """One DocumentRequests document per patient: the request's identifiers and the patient's answer."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    facility, project = req.facility, req.project
    out = []
    for patient, result in zip(patients, response.patients):
        answer = result.model_dump(mode="json", by_alias=True)
        patient_request_id = answer.pop("requestId")
        out.append({
            "id": document_id(patient_request_id),
            "type": DOC_TYPE,
            "requestId": req.request_id,
            "patientRequestId": patient_request_id,
            "importId": req.import_id, "chaseId": req.chase_id, "source": req.source,
            "ehr": response.ehr, "retrievalType": response.retrieval_type,
            "facilityId": facility.facility_id if facility else None,
            "facilityName": facility.facility_name if facility else None,
            "clientId": project.client_id if project else None,
            "clientName": project.client_name if project else None,
            "projectName": project.project_name if project else None,
            "patientId": patient.patient_id,
            "status": "ready" if result.ok else "failed",
            "botFormat": response.bot_format,
            "updatedAt": now,
            **answer,
        })
    return out
