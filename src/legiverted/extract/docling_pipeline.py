"""Policy-restricted Docling PDF pipeline used by Legiverted.

The pinned Docling standard pipeline constructs disabled enrichment stages that
are outside Legiverted's local, non-generative policy. This adapter reuses the
upstream threaded page-processing implementation while constructing only the
models Legiverted permits: page preprocessing, layout, tables, reading order,
heading hierarchy, and the optional discriminative picture classifier.

This module is imported lazily only after the optional Docling dependency has
been detected.
"""

from __future__ import annotations

import itertools
from typing import Any

from docling.models.factories import get_layout_factory, get_table_structure_factory
from docling.models.stages.heading_hierarchy.heading_hierarchy_model import (
    HeadingHierarchyModel,
)
from docling.models.stages.page_assemble.page_assemble_model import (
    PageAssembleModel,
    PageAssembleOptions,
)
from docling.models.stages.page_preprocessing.page_preprocessing_model import (
    PagePreprocessingModel,
    PagePreprocessingOptions,
)
from docling.models.stages.picture_classifier.document_picture_classifier import (
    DocumentPictureClassifier,
)
from docling.models.stages.reading_order.readingorder_model import (
    ReadingOrderModel,
    ReadingOrderOptions,
)
from docling.pipeline.base_pipeline import BasePipeline
from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline


class LegivertedPdfPipeline(StandardPdfPipeline):  # type: ignore[misc]
    """Docling's threaded PDF flow with a policy-restricted enrichment list."""

    def __init__(self, pipeline_options: Any) -> None:
        disallowed_options = (
            "enable_remote_services",
            "allow_external_plugins",
            "generate_page_images",
            "generate_picture_images",
            "do_formula_enrichment",
            "do_code_enrichment",
            "do_picture_description",
            "do_chart_extraction",
        )
        enabled_disallowed = [
            option
            for option in disallowed_options
            if bool(getattr(pipeline_options, option, False))
        ]
        if enabled_disallowed:
            joined = ", ".join(sorted(enabled_disallowed))
            raise ValueError(f"Legiverted Docling policy rejects enabled options: {joined}")

        # Calling StandardPdfPipeline.__init__ would construct every upstream
        # enrichment wrapper, including disabled stages that Legiverted policy
        # does not permit. BasePipeline provides the neutral execution state;
        # this class then installs only the explicitly allowed classifier.
        BasePipeline.__init__(self, pipeline_options)
        self.pipeline_options = pipeline_options
        self._run_seq = itertools.count(1)
        self._page_sizes_by_no: dict[int, Any] = {}

        self.enrichment_pipe = []
        if bool(pipeline_options.do_picture_classification):
            picture_classifier = DocumentPictureClassifier(
                enabled=True,
                artifacts_path=self.artifacts_path,
                options=pipeline_options.picture_classification_options,
                accelerator_options=pipeline_options.accelerator_options,
                enable_remote_services=False,
            )
            # Docling 2.113 uses this model attribute for on-demand page-backend
            # crops. Set it explicitly so recorded and effective scales agree.
            picture_classifier.images_scale = float(pipeline_options.images_scale)
            self.enrichment_pipe.append(picture_classifier)

        if any(not isinstance(model, DocumentPictureClassifier) for model in self.enrichment_pipe):
            raise RuntimeError(
                "Legiverted Docling policy permits only picture classification enrichment."
            )

        self._init_models()

    def _init_models(self) -> None:
        """Initialize only non-generative page-analysis models."""

        artifacts_path = self.artifacts_path
        self.keep_images = bool(
            self.pipeline_options.generate_page_images
            or self.pipeline_options.generate_picture_images
        )
        self.preprocessing_model = PagePreprocessingModel(
            options=PagePreprocessingOptions(images_scale=self.pipeline_options.images_scale)
        )
        self.ocr_model = self._make_ocr_model(artifacts_path)
        layout_factory = get_layout_factory(allow_external_plugins=False)
        self.layout_model = layout_factory.create_instance(
            options=self.pipeline_options.layout_options,
            artifacts_path=artifacts_path,
            accelerator_options=self.pipeline_options.accelerator_options,
            enable_remote_services=False,
        )
        table_factory = get_table_structure_factory(allow_external_plugins=False)
        self.table_model = table_factory.create_instance(
            options=self.pipeline_options.table_structure_options,
            enabled=self.pipeline_options.do_table_structure,
            artifacts_path=artifacts_path,
            accelerator_options=self.pipeline_options.accelerator_options,
            enable_remote_services=False,
        )
        self.assemble_model = PageAssembleModel(options=PageAssembleOptions())
        self.reading_order_model = ReadingOrderModel(options=ReadingOrderOptions())
        self.heading_hierarchy_model = HeadingHierarchyModel(
            options=self.pipeline_options.heading_hierarchy_options
        )
        self.keep_backend = bool(self.pipeline_options.do_picture_classification)
