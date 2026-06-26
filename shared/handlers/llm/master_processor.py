"""Master LLM Processor - SSOT for structured LLM generation with validation and retries.

This is the single source of truth for LLM processing across the entire project.
It provides robust JSON validation, retry logic with followup messages, and optional
semantic QA and deduplication hooks.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from pydantic import BaseModel

from .generator import GenerationResult, LangChainOpenRouterGenerator

logger = logging.getLogger(__name__)


@dataclass
class ProcessorConfig:
    """Configuration for the master LLM processor."""

    # Model settings
    model: str = "google/gemini-2.5-flash"
    temperature: float = 0.2
    max_tokens: int = 2500  # Reduced to fit OpenRouter credit limits (leaves room for prompt)
    max_tokens_ceiling: int = 2500  # Cap to match current credit limits

    # Retry settings
    max_retries: int = 3
    retry_delay_base: float = 1.0  # Base delay in seconds (exponential backoff)
    retry_delay_max: float = 8.0  # Maximum delay between retries

    # Prompt management
    max_prompt_chars: int = 15000  # Truncate error history if prompt exceeds this
    max_error_history: int = 3  # Keep only last N errors when truncating

    # Generator settings
    generator_retries: int = 5  # Retries for HTTP/rate limit errors
    generator_initial_delay: float = 10.0  # Initial delay for rate limit backoff


@dataclass
class ValidationHook:
    """Hook for Tier1 structural validation."""

    def validate(
        self, payload: dict[str, Any], task_type: str | None = None
    ) -> tuple[bool, list[str]]:
        """
        Validate payload structure.

        Args:
            payload: The generated payload to validate
            task_type: Optional task type identifier

        Returns:
            Tuple of (passed: bool, errors: list[str])
        """
        return True, []


@dataclass
class QAHook:
    """Hook for Tier2 semantic QA validation."""

    def review(
        self, payload: dict[str, Any], task_type: str | None = None
    ) -> dict[str, Any]:
        """
        Perform semantic quality review.

        Args:
            payload: The generated payload to review
            task_type: Optional task type identifier

        Returns:
            Dictionary with keys: passed (bool), score (float), issues (list), etc.
        """
        return {"passed": True, "score": 10.0, "issues": []}


@dataclass
class DedupeHook:
    """Hook for content deduplication."""

    def check_duplicate(
        self, payload: dict[str, Any], context: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """
        Check if content is a duplicate.

        Args:
            payload: The generated payload to check
            context: Optional context (e.g., exam_type, section, task_type)

        Returns:
            None if not duplicate, or dict with duplicate info (content_id, similarity, etc.)
        """
        return None


class MasterLLMProcessor:
    """
    Master LLM Processor - SSOT for structured LLM generation.

    Features:
    - Robust JSON validation with multiple extraction strategies
    - Retry logic with followup messages containing validation errors
    - Progressive token limit increases on retry
    - Prompt length guards to prevent token blowups
    - Enhanced logging with telemetry (lengths, costs, attempts)
    - Optional hooks for semantic QA and deduplication
    - Configurable settings for all parameters

    Example:
        ```python
        from shared.handlers.llm import MasterLLMProcessor, ProcessorConfig
        from pydantic import BaseModel

        class MySchema(BaseModel):
            title: str
            content: str

        processor = MasterLLMProcessor(
            api_key="sk-...",
            config=ProcessorConfig(
                model="google/gemini-2.5-flash",
                max_retries=3,
            )
        )

        result = processor.generate(
            prompt="Generate a blog post",
            schema_model=MySchema,
            task_type="blog_post"
        )
        ```
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        config: ProcessorConfig | None = None,
        validation_hook: ValidationHook | None = None,
        qa_hook: QAHook | None = None,
        dedupe_hook: DedupeHook | None = None,
        generator: LangChainOpenRouterGenerator | None = None,
    ):
        """
        Initialize the master LLM processor.

        Args:
            api_key: OpenRouter API key (or set OPENROUTER_API_KEY env var)
            config: Processor configuration (uses defaults if None)
            validation_hook: Optional Tier1 validation hook (no-op default)
            qa_hook: Optional Tier2 semantic QA hook (no-op default)
            dedupe_hook: Optional deduplication hook (no-op default)
            generator: Optional custom generator (creates default if None)
        """
        import os

        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY")
        if not self.api_key:
            raise ValueError(
                "OPENROUTER_API_KEY not provided and not found in environment. "
                "Set OPENROUTER_API_KEY environment variable or pass api_key parameter."
            )

        self.config = config or ProcessorConfig()
        self.validation_hook = validation_hook or ValidationHook()
        self.qa_hook = qa_hook or QAHook()
        self.dedupe_hook = dedupe_hook or DedupeHook()
        self.generator = generator or LangChainOpenRouterGenerator(api_key=self.api_key)

        logger.info(
            f"MasterLLMProcessor initialized (model: {self.config.model}, "
            f"max_retries: {self.config.max_retries})"
        )

    def generate(
        self,
        prompt: str,
        *,
        schema_model: type[BaseModel],
        task_type: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> GenerationResult:
        """
        Generate structured content with validation and retries.

        Args:
            prompt: The prompt to send to the LLM
            schema_model: Pydantic model for structured output validation
            task_type: Optional task type identifier (for validation hooks)
            context: Optional context dict (for dedupe hooks)

        Returns:
            GenerationResult with validated response and metadata

        Raises:
            ValueError: If generation fails after all retries
        """
        current_prompt = prompt
        validation_errors_history: list[str] = []
        total_cost_cents = 0
        start_time = time.time()

        # Determine base max_tokens (can be task-specific)
        base_max_tokens = self.config.max_tokens
        if context and context.get("task_type") == "completion":
            # Completion tasks need more tokens
            base_max_tokens = min(
                max(base_max_tokens, 6000), self.config.max_tokens_ceiling
            )

        logger.info(
            f"Starting generation (prompt: {len(prompt)} chars, "
            f"max_tokens: {base_max_tokens}, model: {self.config.model})"
        )

        for attempt in range(self.config.max_retries):
            attempt_start = time.time()

            # Increase max_tokens on retry if we hit token limits
            current_max_tokens = min(
                base_max_tokens + (attempt * 1000), self.config.max_tokens_ceiling
            )

            logger.info(
                f"Generation attempt {attempt + 1}/{self.config.max_retries} "
                f"(prompt: {len(current_prompt)} chars, max_tokens: {current_max_tokens})"
            )

            # Stage 1: LLM generation
            try:
                result = self.generator.generate(
                    current_prompt,
                    schema_model=schema_model,
                    model=self.config.model,
                    temperature=self.config.temperature,
                    max_tokens=current_max_tokens,
                    max_retries=self.config.generator_retries,
                    initial_delay=self.config.generator_initial_delay,
                )
            except Exception as gen_error:
                error_str = str(gen_error)
                is_timeout = "timeout" in error_str.lower() or "timed out" in error_str.lower()
                is_token_limit = (
                    "length limit" in error_str.lower()
                    or "token" in error_str.lower()
                    or "max_tokens" in error_str.lower()
                )

                if is_timeout:
                    logger.warning(f"Timeout on attempt {attempt + 1}, retrying...")
                    if attempt < self.config.max_retries - 1:
                        delay = min(
                            self.config.retry_delay_base * (2 ** attempt),
                            self.config.retry_delay_max,
                        )
                        time.sleep(delay)
                        continue
                elif is_token_limit:
                    logger.warning(
                        f"Token limit hit on attempt {attempt + 1}, "
                        f"will increase max_tokens on next retry"
                    )
                    if attempt < self.config.max_retries - 1:
                        continue  # Retry with higher token limit
                raise ValueError(f"Generation failed: {error_str}") from gen_error

            if not result.response:
                error_msg = result.error or "Generation succeeded but response is None"
                if attempt < self.config.max_retries - 1:
                    logger.warning(
                        f"Generation attempt {attempt + 1} failed: {error_msg}. Retrying..."
                    )
                    delay = min(
                        self.config.retry_delay_base * (2 ** attempt),
                        self.config.retry_delay_max,
                    )
                    time.sleep(delay)
                    continue
                raise ValueError(
                    f"LLM generation returned no response after {self.config.max_retries} attempts: {error_msg}"
                )

            # Track cost per attempt
            if result.cost_cents:
                total_cost_cents += result.cost_cents
                logger.debug(
                    f"Attempt {attempt + 1} cost: {result.cost_cents} cents "
                    f"(duration: {result.duration_ms} ms)"
                )

            # Stage 2: Structural validation (Tier1)
            passed_tier1, errors = self.validation_hook.validate(
                result.response, task_type
            )

            if passed_tier1:
                # Success! Optional QA and dedupe checks
                qa_result = self.qa_hook.review(result.response, task_type)
                duplicate_info = self.dedupe_hook.check_duplicate(
                    result.response, context
                )

                total_duration_ms = int((time.time() - start_time) * 1000)
                logger.info(
                    f"Generation successful after {attempt + 1} attempts "
                    f"(response: {len(result.raw_text) if result.raw_text else 0} chars, "
                    f"cost: {total_cost_cents} cents, duration: {total_duration_ms} ms)"
                )

                if duplicate_info:
                    logger.warning(
                        f"Content flagged as duplicate: {duplicate_info.get('content_id')} "
                        f"(similarity: {duplicate_info.get('similarity', 0):.2f})"
                    )

                if not qa_result.get("passed", True):
                    logger.warning(
                        f"QA review flagged issues (score: {qa_result.get('score', 0)}): "
                        f"{qa_result.get('issues', [])}"
                    )

                # Update result with metadata
                result.cost_cents = total_cost_cents
                result.duration_ms = total_duration_ms
                result.metadata = {
                    "attempts": attempt + 1,
                    "validation_passed": True,
                    "qa_passed": qa_result.get("passed", True),
                    "duplicate_info": duplicate_info,
                }
                return result

            # Validation failed - prepare feedback prompt for retry
            validation_errors_history.extend(errors)
            error_summary = "; ".join(errors)
            logger.warning(
                f"Validation attempt {attempt + 1}/{self.config.max_retries} failed: {error_summary}. "
                f"Preparing fix prompt..."
            )

            # Build fix prompt with validation errors
            # Truncate error history if prompt gets too long
            errors_to_include = errors
            if len(current_prompt) > self.config.max_prompt_chars and attempt > 0:
                # Keep only most recent errors
                errors_to_include = validation_errors_history[
                    -self.config.max_error_history :
                ]
                logger.warning(
                    f"Prompt too long ({len(current_prompt)} chars), "
                    f"truncating to last {len(errors_to_include)} errors"
                )

            fix_prompt = f"""{prompt}

==== VALIDATION ERRORS FROM PREVIOUS ATTEMPT ====
The previous generation failed validation with these errors:
{chr(10).join(f"- {err}" for err in errors_to_include)}

Please fix these issues:
1. Ensure all required fields are present and correctly formatted
2. Match the exact structure required by the schema
3. Verify all counts match (e.g., number of answers matches number of blanks)
4. Check data types and formats

Generate a corrected version that addresses all validation errors above."""

            current_prompt = fix_prompt

            # Retry delay before next attempt
            if attempt < self.config.max_retries - 1:
                delay = min(
                    self.config.retry_delay_base * (2 ** attempt),
                    self.config.retry_delay_max,
                )
                logger.info(f"Waiting {delay:.1f}s before retry attempt {attempt + 2}...")
                time.sleep(delay)

        # All retries exhausted
        total_duration_ms = int((time.time() - start_time) * 1000)
        message = (
            f"Validation failed after {self.config.max_retries} attempts: "
            + "; ".join(validation_errors_history)
        )
        logger.error(
            f"Generation failed after {self.config.max_retries} attempts "
            f"(total cost: {total_cost_cents} cents, duration: {total_duration_ms} ms)"
        )

        raise ValueError(message)


__all__ = [
    "MasterLLMProcessor",
    "ProcessorConfig",
    "ValidationHook",
    "QAHook",
    "DedupeHook",
    "GenerationResult",
]

