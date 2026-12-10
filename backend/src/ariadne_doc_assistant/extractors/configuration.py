"""The configuration extractor: key changes of watched YAML and JSON files.

Only the watched files that changed between the two versions are compared. A file that cannot be read
at the new version is noted and skipped; the other files are compared as usual. When the old version of
a file cannot be read, the newest readable earlier version from the file's Git history is used instead,
so that nothing that changed while the file was broken is lost.
"""

from __future__ import annotations

from ariadne_doc_assistant.compare import ParsedFile, ParseError, compare_parsed, parse_file
from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors import SourceConnector
from ariadne_doc_assistant.extractors import Extraction

HISTORY_LIMIT = 100  # how far back an earlier readable version is looked for

COULD_NOT_BE_READ = "could_not_be_read"
READ_LENIENTLY = "read_leniently"
COMPARED_WITH_EARLIER_VERSION = "compared_with_earlier_version"
NO_READABLE_EARLIER_VERSION = "no_readable_earlier_version"

CONFIGURATION_SUFFIXES = (".yaml", ".yml", ".json")


def is_configuration(file: str) -> bool:
    """Whether a watched file is read as configuration; other files go to the model only as a diff."""
    return file.lower().endswith(CONFIGURATION_SUFFIXES)


class ConfigurationExtractor:
    def __init__(self, history_limit: int = HISTORY_LIMIT) -> None:
        self.history_limit = history_limit

    def extract(self, sources: SourceConnector, repository: SourceConfig, before: str, after: str) -> Extraction:
        result = Extraction(items=[])
        for file in sources.changed_files(repository, before, after):
            if not is_configuration(file):
                continue
            new = self._read_new(sources, repository, after, file, result)
            if new is False:
                continue
            old = self._read_old(sources, repository, before, file, result)
            result.items.extend(compare_parsed(file, old, new))
        return result

    def _read_new(
        self, sources: SourceConnector, repository: SourceConfig, version: str, file: str, result: Extraction
    ) -> ParsedFile | None | bool:
        text = sources.read_file(repository, version, file)
        if text is None:
            return None  # deleted
        try:
            parsed = parse_file(file, text)
        except ParseError as error:
            result.notes.append({"file": file, "kind": COULD_NOT_BE_READ, "detail": str(error)})
            result.unreadable.append(file)
            return False
        if parsed.warning:
            result.notes.append({"file": file, "kind": READ_LENIENTLY, "detail": parsed.warning})
        return parsed

    def _read_old(
        self, sources: SourceConnector, repository: SourceConfig, version: str, file: str, result: Extraction
    ) -> ParsedFile | None:
        text = sources.read_file(repository, version, file)
        if text is None:
            return None  # the file is new
        try:
            return parse_file(file, text)
        except ParseError:
            pass
        for commit in sources.file_history(repository, version, file, self.history_limit):
            earlier = sources.read_file(repository, commit, file)
            if earlier is None:
                break  # the file did not exist before this point
            try:
                parsed = parse_file(file, earlier)
            except ParseError:
                continue
            result.notes.append({"file": file, "kind": COMPARED_WITH_EARLIER_VERSION, "commit": commit,
                                 "detail": f"{file} was not readable at {version}; compared with {commit}"})
            return parsed
        result.notes.append({"file": file, "kind": NO_READABLE_EARLIER_VERSION,
                             "detail": f"{file} has no readable earlier version; all its keys count as added"})
        return None
