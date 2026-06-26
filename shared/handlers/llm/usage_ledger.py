import logging
import uuid
from typing import Dict, Optional, Any
from decimal import Decimal
import datetime

# We expect the consumer to provide a db connection factory
# In essay-relay-service, this is `app.core.database.get_db_connection`

logger = logging.getLogger(__name__)

class UsageLedger:
    def __init__(self, db_connection_factory):
        self.get_db_connection = db_connection_factory

    def log_transaction(
        self,
        user_id: str,
        request_id: str,
        resource_type: str,
        model_name: str,
        provider: str,
        input_quantity: int,
        output_quantity: int,
        estimated_cost: Decimal,
        context: Optional[Dict[str, Any]] = None
    ):
        """
        Logs a usage transaction to the database.
        Should be called in a background task to avoid blocking the response.
        """
        try:
            if not user_id:
                logger.warning("UsageLedger: No user_id provided, skipping log.")
                return

            total_quantity = input_quantity + output_quantity
            context_json = psycopg2.extras.Json(context or {}) if context else psycopg2.extras.Json({})
            
            # Using raw SQL with psycopg2 as per project pattern
            # Using get_db_connection() context manager
            try:
                # self.get_db_connection can be a context manager itself or return one
                # Adjusting to handle both factory returning conn or context manager
                conn_ctx = self.get_db_connection()
                # Check if it supports __enter__ (context manager)
                if hasattr(conn_ctx, '__enter__'):
                     with conn_ctx as conn:
                        with conn.cursor() as cur:
                            self._insert(cur, user_id, request_id, resource_type, model_name, provider, 
                                         input_quantity, output_quantity, total_quantity, estimated_cost, context_json)
                        # Commit is handled by context manager usually, but let's be safe if it's not
                        # If get_db_connection returns a raw connection, we need to commit.
                        # Assuming the project pattern: with get_db_connection() as conn: ...
                        pass 
                else:
                    # It's a connection object
                     with conn_ctx.cursor() as cur:
                         self._insert(cur, user_id, request_id, resource_type, model_name, provider, 
                                      input_quantity, output_quantity, total_quantity, estimated_cost, context_json)
                     conn_ctx.commit()
            except Exception as db_err:
                 # Attempt to catch specific db connection errors if needed
                 raise db_err

            logger.info(f"UsageLedger: Logged ${estimated_cost:.6f} for user {user_id} ({model_name})")
            
        except Exception as e:
            logger.error(f"UsageLedger: Failed to log transaction: {e}", exc_info=True)

    def _insert(self, cur, user_id, request_id, resource_type, model_name, provider, 
                input_quantity, output_quantity, total_quantity, estimated_cost, context_json):
        cur.execute("""
            INSERT INTO usage_logs (
                user_id, 
                request_id, 
                resource_type, 
                model_name, 
                provider, 
                input_quantity, 
                output_quantity, 
                total_quantity, 
                estimated_cost, 
                context
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
        """, (
            user_id,
            request_id,
            resource_type,
            model_name,
            provider,
            input_quantity,
            output_quantity,
            total_quantity,
            estimated_cost,
            context_json
        ))

# Helper to be imported by services
# In the service, you instance this with your specific DB connection
# usage_ledger = UsageLedger(get_db_connection)
