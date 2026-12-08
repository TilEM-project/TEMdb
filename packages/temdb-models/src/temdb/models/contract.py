from pydantic import ConfigDict

from temdb.models.base import TEMDBModel


class Contract(TEMDBModel):
    """API and package versions used to verify client-server compatibility."""

    model_config = ConfigDict(extra="allow")

    api: str
    server_version: str
    models_version: str
