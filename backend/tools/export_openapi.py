"""Write the API description of the backend to a file, for the types of the frontend.

    python backend/tools/export_openapi.py frontend/openapi.json

No database and no configuration are needed. `npm run api-types` in `frontend/` runs it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ariadne_doc_assistant.api.app import openapi_schema


def main(target: str) -> None:
    Path(target).write_text(json.dumps(openapi_schema(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
