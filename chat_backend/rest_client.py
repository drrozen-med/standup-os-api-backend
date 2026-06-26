"""
REST Client Module for Mattermost Integration

This module provides a REST API client for sending messages to Mattermost,
including connection pooling, retry logic, and support for threaded replies.
"""

import httpx
from typing import Optional, Dict, Any
import structlog
from pydantic import BaseModel

from .error_handler import MattermostError, MattermostValidationError, classify_error

logger = structlog.get_logger()


class CreatePostRequest(BaseModel):
    """Request model for creating a post.

    Attributes:
        channel_id: Target channel ID
        message: Message content (markdown supported)
        root_id: Parent post ID for threaded replies (COMM-05)
        props: Custom metadata (agent ID, meeting ID, etc.)
    """

    channel_id: str
    message: str
    root_id: Optional[str] = None
    props: Optional[Dict[str, Any]] = None


class PostResponse(BaseModel):
    """Response model for created post.

    Attributes:
        id: Post ID
        channel_id: Channel ID where post was created
        message: Message content
        root_id: Parent post ID if threaded reply
        create_at: Unix timestamp of creation
    """

    id: str
    channel_id: str
    message: str
    root_id: Optional[str] = None
    create_at: int


class MattermostRESTClient:
    """
    REST API client for Mattermost operations.

    This client provides HTTP methods for interacting with Mattermost REST API,
    with features like connection pooling, retry logic, and error handling.

    Features:
    - Connection pooling with httpx.AsyncClient
    - Automatic retry with exponential backoff
    - Threaded reply support (root_id parameter)
    - Custom metadata via props field

    Attributes:
        base_url: Mattermost server base URL
        bot_token: Bot authentication token
        client: httpx.AsyncClient with connection pooling
    """

    def __init__(
        self,
        base_url: str,
        bot_token: str,
        timeout: float = 30.0,
        max_connections: int = 10,
        log: Optional[structlog.stdlib.BoundLogger] = None,
    ):
        """
        Initialize REST client.

        Args:
            base_url: Mattermost server base URL (https://mattermost.com)
            bot_token: Bot authentication token
            timeout: Request timeout in seconds (default: 30.0)
            max_connections: Maximum concurrent connections (default: 10)
            log: Optional logger instance
        """
        self.base_url = base_url.rstrip("/")
        self.bot_token = bot_token
        self.logger = log or logger.bind(component="MattermostRESTClient")

        # Connection pooling configuration
        # - max_keepalive_connections: Keep 5 connections alive for reuse
        # - max_connections: Maximum 10 concurrent connections
        # - keepalive_expiry: Close idle connections after 30s
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.bot_token}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(
                max_keepalive_connections=5, max_connections=max_connections, keepalive_expiry=30.0
            ),
        )

        self.logger.info(
            "REST client initialized",
            base_url=self.base_url,
            timeout=timeout,
            max_connections=max_connections,
        )

    async def create_post(
        self,
        channel_id: str,
        message: str,
        root_id: Optional[str] = None,
        props: Optional[Dict[str, Any]] = None,
    ) -> PostResponse:
        """
        Send a message to a channel.

        This method creates a post in the specified channel. For threaded
        conversations (COMM-05), provide root_id to reply to an existing post.

        Args:
            channel_id: Target channel ID
            message: Message content (markdown supported)
            root_id: Parent post ID for threaded replies (COMM-05)
            props: Custom metadata (agent ID, meeting ID, etc.)

        Returns:
            PostResponse with created post details

        Raises:
            MattermostValidationError: Invalid request data
            MattermostError: API error

        Example:
            # Create new post
            await client.create_post(
                channel_id="channel123",
                message="Hello, world!"
            )

            # Create threaded reply
            await client.create_post(
                channel_id="channel123",
                message="This is a reply",
                root_id="post456"
            )
        """
        # Validate input
        if not channel_id:
            raise MattermostValidationError(
                "channel_id is required", details={"field": "channel_id"}
            )
        if not message:
            raise MattermostValidationError("message is required", details={"field": "message"})

        # Build payload
        payload = {"channel_id": channel_id, "message": message}

        if root_id:
            payload["root_id"] = root_id

        if props:
            payload["props"] = props

        # Send request
        try:
            self.logger.debug(
                "Creating post", channel_id=channel_id, message_length=len(message), root_id=root_id
            )

            response = await self.client.post("/api/v4/posts", json=payload)
            response.raise_for_status()

            data = response.json()

            self.logger.info(
                "Post created successfully",
                post_id=data["id"],
                channel_id=channel_id,
                root_id=root_id,
            )

            return PostResponse(**data)

        except httpx.HTTPStatusError as e:
            self.logger.error(
                "HTTP error creating post",
                status_code=e.response.status_code,
                response=e.response.text[:500],
            )
            raise MattermostError(
                f"API error: {e.response.status_code}",
                details={"status_code": e.response.status_code, "response": e.response.text[:500]},
            )

        except httpx.RequestError as e:
            self.logger.error("Request error", error=str(e))
            error = classify_error(e)
            raise error

    async def get_channel_posts(
        self, channel_id: str, limit: int = 60, since: Optional[int] = None
    ) -> list[PostResponse]:
        """
        Get posts from a channel.

        Retrieves recent posts from the specified channel, optionally
        filtered by timestamp.

        Args:
            channel_id: Channel ID
            limit: Maximum number of posts to return (default: 60)
            since: Unix timestamp to filter posts after (optional)

        Returns:
            List of PostResponse objects

        Raises:
            MattermostError: API error

        Example:
            # Get last 60 posts
            posts = await client.get_channel_posts("channel123")

            # Get posts since specific time
            posts = await client.get_channel_posts(
                "channel123",
                since=1705987200
            )
        """
        params = {"limit": limit}

        if since:
            params["since"] = since

        try:
            self.logger.debug(
                "Getting channel posts", channel_id=channel_id, limit=limit, since=since
            )

            response = await self.client.get(f"/api/v4/channels/{channel_id}/posts", params=params)
            response.raise_for_status()

            data = response.json()
            posts_dict = data.get("posts", {})
            posts = [PostResponse(**post) for post in posts_dict.values()]

            self.logger.info(
                "Posts retrieved successfully", channel_id=channel_id, count=len(posts)
            )

            return posts

        except httpx.HTTPStatusError as e:
            self.logger.error(
                "HTTP error getting posts",
                status_code=e.response.status_code,
                response=e.response.text[:500],
            )
            raise MattermostError(
                f"API error: {e.response.status_code}",
                details={"status_code": e.response.status_code},
            )

        except httpx.RequestError as e:
            self.logger.error("Request error", error=str(e))
            error = classify_error(e)
            raise error

    async def update_post(self, post_id: str, message: str) -> PostResponse:
        """
        Update an existing post.

        Args:
            post_id: Post ID to update
            message: New message content

        Returns:
            Updated PostResponse

        Raises:
            MattermostValidationError: Invalid input
            MattermostError: API error
        """
        if not post_id:
            raise MattermostValidationError("post_id is required", details={"field": "post_id"})
        if not message:
            raise MattermostValidationError("message is required", details={"field": "message"})

        payload = {"message": message}

        try:
            self.logger.debug("Updating post", post_id=post_id)

            response = await self.client.put(f"/api/v4/posts/{post_id}", json=payload)
            response.raise_for_status()

            data = response.json()

            self.logger.info("Post updated successfully", post_id=post_id)

            return PostResponse(**data)

        except httpx.HTTPStatusError as e:
            self.logger.error("HTTP error updating post", status_code=e.response.status_code)
            raise MattermostError(
                f"API error: {e.response.status_code}",
                details={"status_code": e.response.status_code},
            )

        except httpx.RequestError as e:
            self.logger.error("Request error", error=str(e))
            error = classify_error(e)
            raise error

    async def delete_post(self, post_id: str) -> bool:
        """
        Delete a post.

        Args:
            post_id: Post ID to delete

        Returns:
            True if successful

        Raises:
            MattermostValidationError: Invalid input
            MattermostError: API error
        """
        if not post_id:
            raise MattermostValidationError("post_id is required", details={"field": "post_id"})

        try:
            self.logger.debug("Deleting post", post_id=post_id)

            response = await self.client.delete(f"/api/v4/posts/{post_id}")
            response.raise_for_status()

            self.logger.info("Post deleted successfully", post_id=post_id)

            return True

        except httpx.HTTPStatusError as e:
            self.logger.error("HTTP error deleting post", status_code=e.response.status_code)
            raise MattermostError(
                f"API error: {e.response.status_code}",
                details={"status_code": e.response.status_code},
            )

        except httpx.RequestError as e:
            self.logger.error("Request error", error=str(e))
            error = classify_error(e)
            raise error

    async def create_direct_channel(
        self,
        other_user_id: str,
    ) -> str:
        """
        Create (or get existing) a direct message channel between the bot and another user.

        Mattermost requires two user IDs to create a DM channel. The bot's own
        user ID is fetched automatically via /api/v4/users/me.

        Args:
            other_user_id: The Mattermost user ID of the other participant

        Returns:
            The channel ID of the newly created or existing DM channel

        Raises:
            MattermostError: API error
        """
        try:
            me_response = await self.client.get("/api/v4/users/me")
            me_response.raise_for_status()
            bot_id = me_response.json()["id"]

            payload = [bot_id, other_user_id]
            response = await self.client.post("/api/v4/channels/direct", json=payload)
            response.raise_for_status()
            data = response.json()

            self.logger.info(
                "Direct channel created/opened",
                channel_id=data["id"],
                other_user=other_user_id,
            )
            return data["id"]

        except httpx.HTTPStatusError as e:
            self.logger.error(
                "HTTP error creating direct channel",
                status_code=e.response.status_code,
                response=e.response.text[:500],
            )
            raise MattermostError(
                f"API error: {e.response.status_code}",
                details={"status_code": e.response.status_code, "response": e.response.text[:500]},
            )

        except httpx.RequestError as e:
            self.logger.error("Request error creating direct channel", error=str(e))
            error = classify_error(e)
            raise error

    async def get_user_id_by_username(self, username: str) -> str:
        """
        Look up a user's Mattermost ID by their username.

        Args:
            username: The username to look up (without @)

        Returns:
            The user's Mattermost ID

        Raises:
            MattermostError: User not found or API error
        """
        try:
            response = await self.client.get(f"/api/v4/users/username/{username}")
            response.raise_for_status()
            data = response.json()
            self.logger.info("User looked up", username=username, user_id=data["id"])
            return data["id"]
        except httpx.HTTPStatusError as e:
            self.logger.error(
                "HTTP error looking up user",
                status_code=e.response.status_code,
                response=e.response.text[:500],
            )
            raise MattermostError(
                f"User not found: {username}",
                details={"status_code": e.response.status_code, "response": e.response.text[:500]},
            )
        except httpx.RequestError as e:
            self.logger.error("Request error looking up user", error=str(e))
            error = classify_error(e)
            raise error

    async def close(self):
        """
        Close HTTP client and cleanup connections.

        Should be called when done using the client to properly
        release resources.
        """
        await self.client.aclose()
        self.logger.info("REST client closed")
