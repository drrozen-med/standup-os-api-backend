"""
LLM Post-Processing Service
Handles tasks like salary extraction, skill parsing, and rephrasing from raw scraped data.
"""
import os
import json
import logging
from dataclasses import dataclass
from typing import Dict, Any, Optional, Literal, Union, Callable
from pydantic import ValidationError

# langchain_openrouter is not a pip package - use fallback
try:
    from langchain_openrouter import OpenRouterLLM
except ImportError:
    OpenRouterLLM = None

from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from pydantic.v1 import BaseModel, Field
from langchain_core.output_parsers import PydanticOutputParser

from .config import llm_config

# Import pydantic compatibility utilities
try:
    from content_gen.utils.pydantic_compat import model_to_dict
except ImportError:
    # Fallback for when content_gen is not available
    def model_to_dict(model):
        return model.dict() if hasattr(model, 'dict') else model

# Setup logging
logger = logging.getLogger(__name__)


@dataclass
class GenerationResult:
    """Result object compatible with content generation pipeline."""
    success: bool
    response: Any = None
    raw_text: str = None
    model_used: str = ""
    cost_cents: int = 0
    duration_ms: int = 0
    error: str = None


class Salary(BaseModel):
    salary_min: Optional[float] = Field(description="The minimum salary.")
    salary_max: Optional[float] = Field(description="The maximum salary.")
    salary_currency: Optional[Literal["USD", "AED", "SAR", "PHP"]] = Field(description="The currency of the salary.")
    salary_period: Optional[Literal["hour", "day", "week", "month", "year"]] = Field(description="The period of the salary.")


class RephrasedJobAd(BaseModel):
    """Model for rephrased job advertisement."""
    title: str = Field(description="The rephrased job title")
    company: str = Field(description="The rephrased company name")
    description: str = Field(description="The rephrased job description")
    requirements: Optional[str] = Field(description="Rephrased requirements section")
    benefits: Optional[str] = Field(description="Rephrased benefits section")
    rephrasing_confidence: float = Field(description="Confidence score (0-1) of the rephrasing quality", ge=0.0, le=1.0)
    original_language: str = Field(description="Detected language of original ad")
    target_audience: str = Field(description="Target audience for the rephrased ad")


class LLMProcessor:
    """
    A generalized service to perform post-processing on scraped data using LLMs
    via OpenRouter API with LangChain.

    This class handles salary extraction from HTML content using structured output parsing.
    """

    def __init__(self, model: Optional[str] = None):
        """
        Initialize the LLM processor.

        Args:
            model: Optional model name override. If None, uses config default.
        """
        self.api_key = llm_config.api_key
        self.model = model or llm_config.model
        self.max_html_length = llm_config.max_html_length

        if not self.api_key:
            raise ValueError("OpenRouter API key not available")

        logger.info(f"LLMProcessor initialized with model: {self.model}")

    def _build_salary_extraction_prompt(self) -> str:
        return """
        You are an expert at extracting salary information from job postings.
        Analyze the following job posting HTML content and extract the salary range, currency, and period.
        If a range is not explicitly given, provide the single amount for both min and max.
        If no salary information is found, return null for all fields.

        Return the information in a JSON object with the following keys:
        {format_instructions}

        Example:
        HTML: "<p>Salary: AED 5,000 - 8,000 per month</p>"
        JSON: {{"salary_min": 5000.0, "salary_max": 8000.0, "salary_currency": "AED", "salary_period": "month"}}

        HTML: "<p>Annual Salary: $60,000</p>"
        JSON: {{"salary_min": 60000.0, "salary_max": 60000.0, "salary_currency": "USD", "salary_period": "year"}}

        HTML: "<p>Competitive salary based on experience</p>"
        JSON: {{"salary_min": null, "salary_max": null, "salary_currency": null, "salary_period": null}}
        """

    async def extract_salary_from_html(self, html_content: Union[str, bytes]) -> Optional[Dict[str, Any]]:
        """
        Extract salary information from HTML content using LLM.

        Args:
            html_content: HTML content as string or bytes

        Returns:
            Dictionary with salary information or None if extraction fails
        """
        try:
            # Convert bytes to string if needed
            if isinstance(html_content, bytes):
                html_content = html_content.decode('utf-8', errors='ignore')

            # Limit HTML content to avoid token limits and API issues
            if len(html_content) > self.max_html_length:
                logger.info(f"HTML content too long ({len(html_content)} chars), truncating to {self.max_html_length}")
                html_content = html_content[:self.max_html_length] + "..."

            # Skip processing if content is too short or appears to be an error
            if len(html_content.strip()) < 50:
                logger.warning(f"HTML content too short ({len(html_content)} chars), skipping extraction")
                return None

            if "error" in html_content.lower() and "not found" in html_content.lower():
                logger.warning("HTML content appears to be an error page, skipping extraction")
                return None

            llm = OpenRouterLLM(
                api_key=self.api_key,
                model=self.model,
                temperature=0.1,
                max_tokens=self.max_html_length
            )
            parser = PydanticOutputParser(pydantic_object=Salary)

            prompt_template = self._build_salary_extraction_prompt()
            prompt = ChatPromptTemplate.from_messages(
                [
                    ("system", prompt_template),
                    ("human", "{html_content}"),
                ]
            ).partial(format_instructions=parser.get_format_instructions())

            chain = prompt | llm | parser

            logger.info(f"Extracting salary from HTML ({len(html_content)} chars) using {self.model}...")
            response = await chain.ainvoke({"html_content": html_content})

            result = response.dict()
            logger.info(f"Successfully extracted salary: {result}")
            return result

        except Exception as e:
            logger.error(f"Error during LLM salary extraction: {e}", exc_info=False)
            return None

    def extract_salary_from_html_sync(self, html_content: Union[str, bytes]) -> Optional[Dict[str, Any]]:
        """
        Synchronous version of salary extraction.
        Note: This creates a new event loop if one doesn't exist.

        Args:
            html_content: HTML content as string or bytes

        Returns:
            Dictionary with salary information or None if extraction fails
        """
        import asyncio

        try:
            loop = asyncio.get_running_loop()
            # If we're already in an async context, we can't use get_running_loop
            if loop.is_running():
                logger.warning("Called sync method from async context, consider using extract_salary_from_html")
                return None
        except RuntimeError:
            # No running loop, we can create one
            pass

        try:
            return asyncio.run(self.extract_salary_from_html(html_content))
        except Exception as e:
            logger.error(f"Error in synchronous salary extraction: {e}")
            return None

    async def rephrase_job_ad(self, job_data: Dict[str, Any], target_audience: str = "professional_nurses") -> Optional[Dict[str, Any]]:
        """
        Rephrase a job advertisement for better appeal to target audience.

        Args:
            job_data: Dictionary containing job information (title, company, description, etc.)
            target_audience: Target audience for rephrasing ("professional_nurses", "entry_level", etc.)

        Returns:
            Dictionary with rephrased job ad data or None if rephrasing fails
        """
        try:
            # Prepare the job data for rephrasing
            job_context = {
                'title': job_data.get('title', ''),
                'company': job_data.get('company', ''),
                'description': job_data.get('description', ''),
                'requirements': job_data.get('requirements', ''),
                'benefits': job_data.get('benefits', ''),
                'location': job_data.get('location', ''),
                'salary_info': self._format_salary_info(job_data)
            }

            # Remove empty fields
            job_context = {k: v for k, v in job_context.items() if v}

            llm = OpenRouterLLM(
                api_key=self.api_key,
                model=self.model,
                temperature=0.1,
                max_tokens=self.max_html_length
            )
            parser = PydanticOutputParser(pydantic_object=RephrasedJobAd)

            prompt_template = self._build_rephrasing_prompt(target_audience)
            # Format job details as simple text to avoid template variable conflicts
            job_details_parts = []
            for key, value in job_context.items():
                if value:  # Only include non-empty values
                    job_details_parts.append(f"{key.title()}: {str(value).strip()}")

            job_details_text = "Job Details:\n" + "\n".join(job_details_parts)

            prompt = ChatPromptTemplate.from_messages(
                [
                    ("system", prompt_template),
                    ("human", job_details_text),
                ]
            ).partial(format_instructions=parser.get_format_instructions())

            chain = prompt | llm | parser

            logger.info(f"Rephrasing job ad for target audience: {target_audience}")
            response = await chain.ainvoke({})

            result = response.dict()
            logger.info(f"Successfully rephrased job ad with confidence: {result['rephrasing_confidence']}")
            return result

        except Exception as e:
            logger.error(f"Error during job ad rephrasing: {e}", exc_info=False)
            return None

    def rephrase_job_ad_sync(self, job_data: Dict[str, Any], target_audience: str = "professional_nurses") -> Optional[Dict[str, Any]]:
        """
        Synchronous version of job ad rephrasing.
        """
        import asyncio

        try:
            loop = asyncio.get_running_loop()
            if loop.is_running():
                logger.warning("Called sync method from async context, consider using rephrase_job_ad")
                return None
        except RuntimeError:
            pass

        try:
            return asyncio.run(self.rephrase_job_ad(job_data, target_audience))
        except Exception as e:
            logger.error(f"Error in synchronous job ad rephrasing: {e}")
            return None

    def _format_salary_info(self, job_data: Dict[str, Any]) -> str:
        """Format salary information for rephrasing context."""
        salary_parts = []
        if job_data.get('salary_min'):
            salary_parts.append(f"min: {job_data['salary_min']}")
        if job_data.get('salary_max'):
            salary_parts.append(f"max: {job_data['salary_max']}")
        if job_data.get('salary_currency'):
            salary_parts.append(f"currency: {job_data['salary_currency']}")
        if job_data.get('salary_period'):
            salary_parts.append(f"period: {job_data['salary_period']}")

        return " | ".join(salary_parts) if salary_parts else ""

    def _build_rephrasing_prompt(self, target_audience: str) -> str:
        """Build the rephrasing prompt based on target audience."""
        audience_guidelines = {
            "professional_nurses": """
            - Use professional, encouraging language
            - Highlight career growth and development opportunities
            - Emphasize work-life balance and benefits
            - Focus on challenging and rewarding aspects of nursing
            - Maintain clinical and technical accuracy
            """,
            "entry_level": """
            - Use welcoming, supportive language
            - Emphasize learning opportunities and mentorship
            - Highlight training programs and career progression
            - Focus on supportive work environment
            - Simplify complex medical terminology
            """,
            "experienced_nurses": """
            - Use advanced professional language
            - Highlight leadership and specialization opportunities
            - Emphasize autonomy and decision-making
            - Focus on challenging cases and advanced practice
            - Include research and professional development
            """
        }

        guidelines = audience_guidelines.get(target_audience, audience_guidelines["professional_nurses"])

        return f"""
        You are an expert at rephrasing job advertisements to appeal to specific target audiences.

        TARGET AUDIENCE: {target_audience.replace('_', ' ').title()}

        REPHRASING GUIDELINES:
        {guidelines}

        GENERAL RULES:
        - Maintain all factual information (salary, location, requirements)
        - Keep the same core responsibilities and qualifications
        - Improve readability and engagement
        - Use appropriate professional tone
        - Ensure cultural sensitivity and inclusivity
        - Remove any potentially discriminatory language
        - Highlight positive aspects and opportunities
        - Keep similar length to original

        OUTPUT FORMAT: Return a JSON object with exactly these fields:
        - title: The rephrased job title (string)
        - company: The rephrased company name (string)
        - description: The rephrased job description (string)
        - requirements: Rephrased requirements as a single text block (string, optional)
        - benefits: Rephrased benefits as a single text block (string, optional)
        - rephrasing_confidence: Confidence score (0.0-1.0) of rephrasing quality (number)
        - original_language: Detected language of original ad (string)
        - target_audience: The target audience (string, same as input)
        """

    def generate(
        self,
        prompt: str,
        *,
        model: str,
        schema_model=None,
        temperature: float = 0.2,
        max_tokens: int = 2500,  # Reduced to fit OpenRouter credit limits (leaves room for prompt)
        max_retries: int = 2,
        validation_callback=None,
    ):
        """
        Generate structured content using the LLM with LangChain integration.

        Features:
        - LangChain ChatOpenAI integration with OpenRouter
        - Pydantic schema validation for structured output
        - Automatic retry logic for JSON parsing failures
        - Custom validation callbacks for complex requirements

        Args:
            prompt: The prompt to send to the LLM
            model: OpenRouter model name (e.g., 'minimax/minimax-m2')
            schema_model: Optional Pydantic model for structured output validation
            temperature: Sampling temperature (0.0 to 1.0)
            max_tokens: Maximum tokens in response
            max_retries: Maximum retry attempts for failed validations
            validation_callback: Optional callback function for custom validation logic

        Returns:
            GenerationResult with structured response and metadata
        """
        import time
        start_time = time.time()

        try:
            # Track token limit issues for retry
            current_max_tokens = max_tokens

            # Try LangChain structured output first (if schema provided)
            if schema_model:
                try:
                    logger.info(f"Attempting structured output with {schema_model.__name__}")
                    structured_llm = llm.with_structured_output(schema_model)
                    response = structured_llm.invoke(prompt)
                    duration_ms = int((time.time() - start_time) * 1000)

                    # Convert Pydantic model to dict
                    response_dict = model_to_dict(response)

                    # Apply custom validation if provided
                    if validation_callback and not validation_callback(response_dict):
                        raise ValueError("Custom validation failed")

                    return GenerationResult(
                        success=True,
                        response=response_dict,
                        raw_text=json.dumps(response_dict, ensure_ascii=False),
                        model_used=model,
                        cost_cents=0,
                        duration_ms=duration_ms,
                        error=None
                    )

                except Exception as structured_error:
                    logger.warning(f"Structured output failed: {structured_error}, falling back to text parsing")

            # Fallback: Regular text generation with manual JSON parsing and retries
            for attempt in range(max_retries + 1):
                try:
                    logger.info(f"Text generation attempt {attempt + 1}/{max_retries + 1}")
                    
                    # Increase max_tokens on retry if we hit token limits
                    if attempt > 0:
                        current_max_tokens = min(max_tokens + (attempt * 200), 2500)  # Cap at 2500 for credit limits
                        logger.info(f"Increasing max_tokens to {current_max_tokens} for retry attempt {attempt + 1}")

                    # Initialize LLM with current max_tokens
                    llm = ChatOpenAI(
                        model=model,
                        api_key=self.api_key,
                        base_url="https://openrouter.ai/api/v1",
                        temperature=temperature,
                        max_tokens=current_max_tokens,
                    )

                    # Enhanced prompt for JSON generation
                    enhanced_prompt = prompt
                    if schema_model and attempt > 0:
                        # Add retry instructions for better JSON generation
                        enhanced_prompt = f"""{prompt}

IMPORTANT: Your previous response was not valid JSON or was truncated. Please respond with ONLY a valid JSON object matching this schema:
{schema_model.model_json_schema()}

Do not include any explanation, just the JSON object. Ensure the response is complete and not truncated."""

                    response = llm.invoke(enhanced_prompt)
                    raw_content = response.content if hasattr(response, 'content') else str(response)

                    # If no schema validation needed, return raw response
                    if not schema_model:
                        duration_ms = int((time.time() - start_time) * 1000)
                        return GenerationResult(
                            success=True,
                            response=raw_content,
                            raw_text=raw_content,
                            model_used=model,
                            cost_cents=0,
                            duration_ms=duration_ms,
                            error=None
                        )

                    # Parse and validate JSON response
                    try:
                        # Extract JSON from response (handle cases where LLM adds extra text)
                        json_content = self._extract_json_from_text(raw_content)
                        parsed_data = json.loads(json_content)

                        # Validate with Pydantic model
                        validated = schema_model(**parsed_data)
                        response_dict = model_to_dict(validated)

                        # Apply custom validation if provided
                        if validation_callback and not validation_callback(response_dict):
                            if attempt < max_retries:
                                logger.warning(f"Custom validation failed, retrying... (attempt {attempt + 1})")
                                continue
                            else:
                                raise ValueError("Custom validation failed after all retries")

                        duration_ms = int((time.time() - start_time) * 1000)
                        return GenerationResult(
                            success=True,
                            response=response_dict,
                            raw_text=raw_content,
                            model_used=model,
                            cost_cents=0,
                            duration_ms=duration_ms,
                            error=None
                        )

                    except (json.JSONDecodeError, ValidationError) as parse_error:
                        if attempt < max_retries:
                            logger.warning(f"JSON parsing/validation failed: {parse_error}, retrying... (attempt {attempt + 1})")
                            continue
                        else:
                            # All retries exhausted
                            logger.error(f"Failed to parse/validate JSON after {max_retries + 1} attempts")
                            duration_ms = int((time.time() - start_time) * 1000)
                            return GenerationResult(
                                success=False,
                                response={"raw_content": raw_content, "parse_error": str(parse_error)},
                                raw_text=raw_content,
                                model_used=model,
                                cost_cents=0,
                                duration_ms=duration_ms,
                                error=f"JSON validation failed after retries: {parse_error}"
                            )

                except Exception as attempt_error:
                    if attempt < max_retries:
                        logger.warning(f"Attempt {attempt + 1} failed: {attempt_error}, retrying...")
                        continue
                    else:
                        duration_ms = int((time.time() - start_time) * 1000)
                        return GenerationResult(
                            success=False,
                            response=None,
                            raw_text=None,
                            model_used=model,
                            cost_cents=0,
                            duration_ms=duration_ms,
                            error=f"All retry attempts failed: {attempt_error}"
                        )

        except Exception as e:
            logger.error(f"LLM generation failed: {e}", exc_info=True)
            duration_ms = int((time.time() - start_time) * 1000)
            return GenerationResult(
                success=False,
                response=None,
                raw_text=None,
                model_used=model,
                cost_cents=0,
                duration_ms=duration_ms,
                error=str(e)
            )

    def _extract_json_from_text(self, text: str) -> str:
        """
        Extract JSON from LLM response text, handling cases where extra text is included.

        This handles common LLM output patterns like:
        - "Here's the JSON: {..." -> extracts {...}
        - "```{json}...```" -> extracts content between code blocks
        - Mixed text with JSON -> finds first valid JSON object
        """
        import json
        import re

        text = text.strip()

        # Try to find JSON in code blocks first
        code_block_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
        match = re.search(code_block_pattern, text, re.DOTALL)
        if match:
            return match.group(1)

        # Look for JSON object/array patterns
        json_patterns = [
            r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}',  # Simple objects
            r'\[.*\]',  # Arrays
        ]

        for pattern in json_patterns:
            match = re.search(pattern, text, re.DOTALL)
            if match:
                candidate = match.group(0)
                try:
                    json.loads(candidate)  # Validate it's actually JSON
                    return candidate
                except json.JSONDecodeError:
                    continue

        # If no patterns found, return the whole text and let caller handle it
        return text

    def get_config(self) -> Dict[str, Any]:
        """Get current configuration."""
        return {
            'model': self.model,
            'max_html_length': self.max_html_length,
            'api_key_loaded': bool(self.api_key),
        }

async def main():
    """Example usage for testing the LLMProcessor."""
    sample_html = """
    <html>
        <body>
            <h1>Registered Nurse</h1>
            <p>We are hiring a nurse for our facility in Dubai.</p>
            <div class="salary-info">
                <span>Compensation: 15,000 - 20,000 AED per month</span>
            </div>
        </body>
    </html>
    """

    # The load_dotenv call is now handled in __init__
    processor = LLMProcessor()
    salary = await processor.extract_salary_from_html(sample_html)

    if salary:
        print("Successfully extracted salary:")
        print(json.dumps(salary, indent=2))
    else:
        print("Could not extract salary.")


if __name__ == '__main__':
    asyncio.run(main())
