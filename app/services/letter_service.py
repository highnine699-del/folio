"""LetterService: templates, fields and generation (specification 16.6).

A supervisor registers a Word template (.docx with Jinja placeholders), chooses
the type and label of each field, and every member of staff can then fill in
the form and make a letter. Word output is always written; PDF output is made
only when Microsoft Word or LibreOffice headless is available, and the user
is told plainly when it is not.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable as CollectionCallable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import Template as TemplateRow
from app.db.models import utcnow
from app.errors import FolioError, NotFoundError, ValidationError
from app.letters import filler, template_store
from app.security.permissions import ActorContext, authorize
from app.services.audit_service import AuditService

logger = logging.getLogger("folio.letters")

KINDS = ("letter", "memo", "report")
FIELD_TYPES = ("text", "number", "date")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str  # 'text', 'number' or 'date'
    label: str


@dataclass(frozen=True)
class Template:
    id: int
    name: str
    kind: str
    file_path: str
    fields: tuple[FieldSpec, ...]
    created_at: str


@dataclass(frozen=True)
class GeneratedLetter:
    template_id: int
    file_name: str
    docx_path: str
    pdf_path: str | None
    pdf_requested: bool
    pdf_message: str | None


class LetterService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AppConfig,
        audit: AuditService,
        *,
        pdf_converter: CollectionCallable[[str, str], str | None] | None = None,
        clock: CollectionCallable[[], datetime] | None = None,
    ):
        self._session_factory = session_factory
        self._config = config
        self._audit = audit
        self._pdf_converter = pdf_converter
        self._clock = clock or (lambda: datetime.now(UTC))

    # -- helpers ----------------------------------------------------------
    def _load_row(self, session: Session, template_id: int) -> TemplateRow:
        row = session.get(TemplateRow, template_id)
        if row is None:
            raise NotFoundError(strings.t("error_letter_template_missing"))
        return row

    def _fields_from_row(self, row: TemplateRow) -> list[dict[str, str]]:
        return template_store.fields_from_json(row.fields_json)

    def _to_fields(self, rows: list[dict[str, str]]) -> tuple[FieldSpec, ...]:
        return tuple(
            FieldSpec(
                name=item["name"], type=item["type"], label=item["label"]
            )
            for item in rows
        )

    def _exclusive_path(self, directory: Path, stem: str, suffix: str) -> Path:
        for index in range(1, 10000):
            name = f"{stem}{suffix}" if index == 1 else f"{stem}_{index}{suffix}"
            candidate = directory / name
            try:
                with open(candidate, "xb"):
                    pass
                return candidate
            except FileExistsError:
                continue
            except OSError as exc:
                logger.warning("Could not prepare the output file: %s", exc)
                raise FolioError(
                    strings.t("error_letter_generate_failed"), retryable=True
                ) from exc
        raise FolioError(strings.t("error_letter_generate_failed"), retryable=True)

    # -- public contract (specification 16.6) ----------------------------
    @authorize("register_letter_template")
    def register_template(
        self, actor: ActorContext, docx_path: str, name: str, kind: str = "letter"
    ) -> Template:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValidationError(strings.t("error_letter_name_required"))
        if kind not in KINDS:
            raise ValidationError(strings.t("error_letter_kind"))
        source = Path(docx_path).expanduser()
        if not source.is_file():
            raise ValidationError(strings.t("error_letter_file_not_found"))
        if source.suffix.lower() != ".docx":
            raise ValidationError(strings.t("error_letter_not_word"))

        placeholders = template_store.detect_placeholders(source)
        if not placeholders:
            found = template_store.find_placeholder_candidates(source)
            found_text = ", ".join(found) if found else strings.t("letters_none_found")
            raise ValidationError(
                strings.t("error_letter_no_placeholders", found=found_text)
            )
        fields = template_store.default_fields(placeholders)
        fields_json = template_store.fields_to_json(fields)

        rel = template_store.store_template_copy(self._config, source, clean_name)

        now = utcnow()
        template_id: int
        try:
            with self._session_factory.begin() as session:
                row = TemplateRow(
                    name=clean_name,
                    kind=kind,
                    file_path=rel,
                    fields_json=fields_json,
                    created_at=now,
                )
                session.add(row)
                session.flush()
                template_id = int(row.id)
        except SQLAlchemyError as exc:
            try:
                (self._config.data_root / rel).unlink(missing_ok=True)
            except OSError:
                pass
            logger.warning("Could not save the template record: %s", exc)
            raise FolioError(
                strings.t("error_letter_template_copy"), retryable=True
            ) from exc
        try:
            self._audit.record(
                actor, "admin", "register_letter_template", f"template:{template_id}"
            )
        except FolioError:
            pass
        return Template(
            id=template_id,
            name=clean_name,
            kind=kind,
            file_path=rel,
            fields=self._to_fields(fields),
            created_at=now,
        )

    @authorize("register_letter_template")
    def create_sample_template(
        self, actor: ActorContext, name: str | None = None
    ) -> Template:
        """Make a small Word sample with {{name}} placeholders and register it."""
        clean_name = (name or strings.t("letters_sample_name")).strip() or strings.t(
            "letters_sample_name"
        )
        directory = self._config.templates_dir
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FolioError(
                strings.t("error_letter_template_copy"), retryable=True
            ) from exc
        temp_path = directory / f".sample-{secrets.token_hex(4)}.docx"
        try:
            template_store.write_sample_template(temp_path)
        except OSError as exc:
            raise FolioError(
                strings.t("error_letter_template_copy"), retryable=True
            ) from exc
        try:
            return self.register_template(actor, str(temp_path), clean_name)
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    @authorize("generate_letters")
    def list_templates(self, actor: ActorContext) -> list[Template]:
        with self._session_factory() as session:
            rows = (
                session.query(TemplateRow)
                .order_by(TemplateRow.name, TemplateRow.id)
                .all()
            )
            templates: list[Template] = []
            for row in rows:
                fields = self._fields_from_row(row)
                templates.append(
                    Template(
                        id=row.id,
                        name=row.name,
                        kind=row.kind,
                        file_path=row.file_path,
                        fields=self._to_fields(fields),
                        created_at=row.created_at,
                    )
                )
            return templates

    @authorize("generate_letters")
    def get_fields(self, actor: ActorContext, template_id: int) -> list[FieldSpec]:
        with self._session_factory() as session:
            row = self._load_row(session, template_id)
            fields = self._fields_from_row(row)
            return [FieldSpec(**item) for item in fields]

    @authorize("register_letter_template")
    def save_fields(
        self, actor: ActorContext, template_id: int, fields: list[Any]
    ) -> list[FieldSpec]:
        if not isinstance(fields, list):
            raise ValidationError(strings.t("error_letter_field_type"))
        with self._session_factory() as session:
            row = self._load_row(session, template_id)
            template_path = self._config.data_root / row.file_path
            if not template_path.is_file():
                raise ValidationError(strings.t("error_letter_template_missing"))
            placeholders = template_store.detect_placeholders(template_path)
            if not placeholders:
                raise ValidationError(strings.t("error_letter_no_placeholders"))
            placeholder_set = set(placeholders)
            # Normalise the incoming fields into dictionaries.
            incoming: list[dict[str, str]] = []
            for item in fields:
                if isinstance(item, FieldSpec):
                    incoming.append(
                        {"name": item.name, "type": item.type, "label": item.label}
                    )
                elif isinstance(item, dict):
                    incoming.append(
                        {
                            "name": str(item.get("name", "")).strip(),
                            "type": str(item.get("type", "text")).strip(),
                            "label": str(item.get("label", "")).strip(),
                        }
                    )
                else:
                    raise ValidationError(strings.t("error_letter_field_type"))
            incoming_names = [item["name"] for item in incoming]
            if sorted(incoming_names) != sorted(placeholder_set):
                raise ValidationError(
                    strings.t("error_letter_fields_mismatch")
                )
            if len(set(incoming_names)) != len(incoming_names):
                raise ValidationError(strings.t("error_letter_fields_mismatch"))
            # Order by the placeholder list and fill in labels/types.
            by_name = {item["name"]: item for item in incoming}
            clean_fields: list[dict[str, str]] = []
            for placeholder in sorted(placeholders):
                item = by_name[placeholder]
                ftype = item["type"]
                if ftype not in FIELD_TYPES:
                    raise ValidationError(strings.t("error_letter_field_type"))
                label = item["label"] or template_store.humanize(placeholder)
                if not label:
                    raise ValidationError(
                        strings.t("error_letter_field_label", field=placeholder)
                    )
                clean_fields.append(
                    {"name": placeholder, "type": ftype, "label": label}
                )
            fields_json = template_store.fields_to_json(clean_fields)
            try:
                with self._session_factory.begin() as write_session:
                    target = write_session.get(TemplateRow, template_id)
                    if target is None:
                        raise NotFoundError(
                            strings.t("error_letter_template_missing")
                        )
                    target.fields_json = fields_json
            except SQLAlchemyError as exc:
                logger.warning("Could not save the template fields: %s", exc)
                raise FolioError(
                    strings.t("error_letter_template_copy"), retryable=True
                ) from exc
        try:
            self._audit.record(
                actor, "admin", "update_letter_template", f"template:{template_id}"
            )
        except FolioError:
            pass
        return [FieldSpec(**item) for item in clean_fields]

    @authorize("generate_letters")
    def generate(
        self,
        actor: ActorContext,
        template_id: int,
        values: dict[str, Any],
        make_pdf: bool = True,
    ) -> GeneratedLetter:
        with self._session_factory() as session:
            row = self._load_row(session, template_id)
            template_name = row.name
            rel = row.file_path
            fields = self._fields_from_row(row)
        template_path = self._config.data_root / rel
        if not template_path.is_file():
            raise ValidationError(strings.t("error_letter_template_missing"))
        # Re-detect placeholders so every one is covered even if the stored
        # field list is older than the template file.
        placeholders = template_store.detect_placeholders(template_path)
        placeholder_set = set(placeholders)
        known_names = {item["name"] for item in fields}
        for placeholder in placeholders:
            if placeholder not in known_names:
                fields.append(
                    {
                        "name": placeholder,
                        "type": "text",
                        "label": template_store.humanize(placeholder),
                    }
                )
        # Keep fields for known placeholders only; drop stale ones.
        fields = [item for item in fields if item["name"] in placeholder_set]
        if not fields and placeholders:
            fields = template_store.default_fields(placeholders)

        clean_values = filler.prepare_values(fields, values)

        directory = self._config.letters_dir
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("Could not prepare the letters folder: %s", exc)
            raise FolioError(
                strings.t("error_letter_template_copy"), retryable=True
            ) from exc
        stem = template_store.safe_file_stem(template_name, fallback="letter")
        stamp = self._clock().strftime("%Y%m%d_%H%M%S")
        base_stem = f"{stem}_{stamp}"
        candidate = self._exclusive_path(directory, base_stem, ".docx")

        context = {item["name"]: clean_values[item["name"]] for item in fields}
        try:
            filler.render_docx(template_path, context, candidate)
        except Exception:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
            logger.exception("Could not render the letter")
            raise FolioError(strings.t("error_letter_generate_failed"), retryable=True)

        pdf_path: str | None = None
        pdf_message: str | None = None
        if make_pdf:
            desired_pdf = candidate.with_suffix(".pdf")
            converter = self._pdf_converter if self._pdf_converter is not None else filler.convert_to_pdf
            try:
                result = converter(str(candidate), str(desired_pdf))
            except Exception:
                logger.exception("PDF conversion raised")
                result = None
            if result and Path(result).is_file() and Path(result).stat().st_size > 0:
                pdf_path = str(Path(result))
            else:
                try:
                    desired_pdf.unlink(missing_ok=True)
                except OSError:
                    pass
                pdf_message = strings.t("error_letter_pdf_unavailable")

        output_rel = candidate.relative_to(self._config.data_root).as_posix()
        try:
            self._audit.record(actor, "read", "generate_letter", output_rel)
        except FolioError:
            pass
        return GeneratedLetter(
            template_id=template_id,
            file_name=candidate.name,
            docx_path=str(candidate),
            pdf_path=pdf_path,
            pdf_requested=bool(make_pdf),
            pdf_message=pdf_message,
        )
