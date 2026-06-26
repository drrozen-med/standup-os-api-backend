"""Example usage of the Master LLM Processor.

This file demonstrates how to use the SSOT master processor for LLM generation.
"""

from pydantic import BaseModel, Field

from .master_processor import MasterLLMProcessor, ProcessorConfig


# Example 1: Basic usage with simple schema
class SimpleBlogPost(BaseModel):
    """Simple blog post schema."""
    title: str = Field(..., min_length=10, max_length=200)
    content: str = Field(..., min_length=100)
    tags: list[str] = Field(default_factory=list)


def example_basic_usage():
    """Basic usage example."""
    processor = MasterLLMProcessor(
        # api_key="sk-...",  # Or set OPENROUTER_API_KEY env var
        config=ProcessorConfig(
            model="google/gemini-2.5-flash",
            max_retries=3,
            temperature=0.2,
        )
    )

    result = processor.generate(
        prompt="Write a blog post about nursing careers in the Gulf region",
        schema_model=SimpleBlogPost,
        task_type="blog_post",
    )

    if result.success:
        print(f"✅ Generated: {result.response['title']}")
        print(f"Cost: {result.cost_cents} cents")
        print(f"Duration: {result.duration_ms} ms")
    else:
        print(f"❌ Failed: {result.error}")


# Example 2: With custom validation hook
from .master_processor import ValidationHook


class CustomValidator(ValidationHook):
    """Custom validation hook example."""

    def validate(
        self, payload: dict, task_type: str | None = None
    ) -> tuple[bool, list[str]]:
        """Validate payload with custom rules."""
        errors = []

        # Check required fields
        if "title" not in payload:
            errors.append("Missing required field: title")

        # Check content quality
        content = payload.get("content", "")
        if len(content) < 100:
            errors.append("Content must be at least 100 characters")

        # Check tags
        tags = payload.get("tags", [])
        if len(tags) > 10:
            errors.append("Too many tags (max 10)")

        return len(errors) == 0, errors


def example_with_validation():
    """Example with custom validation."""
    processor = MasterLLMProcessor(
        # api_key="sk-...",
        config=ProcessorConfig(max_retries=3),
        validation_hook=CustomValidator(),
    )

    result = processor.generate(
        prompt="Write a blog post",
        schema_model=SimpleBlogPost,
        task_type="blog_post",
    )

    print(f"Result: {result.success}")


# Example 3: With QA and dedupe hooks
from .master_processor import QAHook, DedupeHook


class CustomQA(QAHook):
    """Custom QA hook example."""

    def review(self, payload: dict, task_type: str | None = None) -> dict:
        """Review content quality."""
        score = 8.5  # Calculate based on payload
        return {
            "passed": score >= 7.0,
            "score": score,
            "issues": [] if score >= 7.0 else ["Quality below threshold"],
        }


class CustomDedupe(DedupeHook):
    """Custom dedupe hook example."""

    def check_duplicate(
        self, payload: dict, context: dict | None = None
    ) -> dict | None:
        """Check for duplicates."""
        # In real implementation, check against database
        return None  # No duplicates found


def example_with_all_hooks():
    """Example with all hooks."""
    processor = MasterLLMProcessor(
        # api_key="sk-...",
        config=ProcessorConfig(max_retries=3),
        validation_hook=CustomValidator(),
        qa_hook=CustomQA(),
        dedupe_hook=CustomDedupe(),
    )

    result = processor.generate(
        prompt="Write a blog post",
        schema_model=SimpleBlogPost,
        task_type="blog_post",
        context={"exam_type": "IELTS", "section": "writing"},
    )

    print(f"Result: {result.success}")


if __name__ == "__main__":
    print("Master LLM Processor Examples")
    print("=" * 50)
    print("\nNote: Set OPENROUTER_API_KEY environment variable to run examples")
    print("\nExample 1: Basic usage")
    print("Example 2: With validation hook")
    print("Example 3: With all hooks")

