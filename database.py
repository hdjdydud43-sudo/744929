"""
database.py — MongoDB Atlas layer (motor async driver)
Collections: users, orders, transactions, s3_accounts, counters
URI from config.json → mongodb_uri
"""

import asyncio
import logging
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument

logger = logging.getLogger(__name__)

DB_NAME = "egoistic_store"


class Database:
    def __init__(self, uri: str):
        self._client = AsyncIOMotorClient(uri)
        self._db     = self._client[DB_NAME]
        self.users        = self._db["users"]
        self.orders       = self._db["orders"]
        self.transactions = self._db["transactions"]
        self.s3_accounts  = self._db["s3_accounts"]
        self.counters     = self._db["counters"]
        self.deposits     = self._db["deposits"]

    async def init_indexes(self):
        await self.users.create_index("user_id", unique=True)
        await self.orders.create_index("user_id")
        await self.orders.create_index("order_no")
        await self.transactions.create_index("user_id")
        await self.s3_accounts.create_index("id", unique=True)
        await self.deposits.create_index("user_id")
        await self.deposits.create_index("status")
        logger.info("MongoDB indexes ensured")

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _now(self) -> str:
        return datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")

    def _date(self) -> str:
        return datetime.now(timezone.utc).strftime("%d %b %Y")

    async def _next_id(self, name: str) -> int:
        """Auto-increment counter for s3_accounts."""
        doc = await self.counters.find_one_and_update(
            {"_id": name},
            {"$inc": {"seq": 1}},
            upsert=True,
            return_document=ReturnDocument.AFTER
        )
        return doc["seq"]

    # ── Users ──────────────────────────────────────────────────────────────────

    async def upsert_user(self, user_id: int, username: str, first_name: str):
        await self.users.update_one(
            {"user_id": user_id},
            {
                "$set":      {"username": username or "", "first_name": first_name or ""},
                "$setOnInsert": {
                    "user_id":     user_id,
                    "balance":     0.0,
                    "joined_at":   self._date(),
                    "tos_accepted": False,
                },
            },
            upsert=True
        )

    async def get_user(self, user_id: int) -> dict | None:
        doc = await self.users.find_one({"user_id": user_id})
        return doc

    async def accept_tos(self, user_id: int):
        await self.users.update_one({"user_id": user_id}, {"$set": {"tos_accepted": True}})

    async def add_balance(self, user_id: int, amount: float):
        await self.users.update_one({"user_id": user_id}, {"$inc": {"balance": amount}})

    async def deduct_balance(self, user_id: int, amount: float):
        await self.users.update_one({"user_id": user_id}, {"$inc": {"balance": -amount}})

    async def try_deduct(self, user_id: int, amount: float) -> bool:
        """Atomically take `amount` from the wallet. False if balance is too low."""
        amount = round(float(amount), 2)
        if amount <= 0:
            return True
        doc = await self.users.find_one_and_update(
            {"user_id": user_id, "balance": {"$gte": amount - 1e-9}},
            {"$inc": {"balance": -amount}},
        )
        return doc is not None

    async def list_users(self, page: int = 0, per_page: int = 10) -> tuple[list, int]:
        total = await self.users.count_documents({})
        cursor = self.users.find({}).skip(page * per_page).limit(per_page)
        docs = await cursor.to_list(length=per_page)
        return docs, total

    # ── Orders ─────────────────────────────────────────────────────────────────

    async def add_order(self, user_id: int, item: str, price: float, server: int,
                        order_no: str = "", data: str = "", phone: str = ""):
        await self.orders.insert_one({
            "user_id":    user_id,
            "item":       item,
            "price":      price,
            "server":     server,
            "order_no":   order_no,
            "data":       data,
            "phone":      phone,
            "created_at": self._now(),
        })

    async def order_owned_by_other(self, user_id: int, order_no: str) -> bool:
        """True only if this order_no is stored under a different user."""
        doc = await self.orders.find_one({"order_no": order_no}, {"user_id": 1})
        return doc is not None and doc.get("user_id") != user_id

    async def get_order(self, user_id: int, order_no: str) -> dict | None:
        return await self.orders.find_one({"user_id": user_id, "order_no": order_no})

    async def list_all_orders(self, page: int = 0, per_page: int = 5, user_id: int = None) -> tuple[list, int]:
        query = {"user_id": user_id} if user_id is not None else {}
        total = await self.orders.count_documents(query)
        cursor = self.orders.find(query).sort("_id", -1).skip(page * per_page).limit(per_page)
        docs = await cursor.to_list(length=per_page)
        return docs, total

    async def get_orders(self, user_id: int) -> list:
        cursor = self.orders.find({"user_id": user_id}).sort("_id", -1)
        return await cursor.to_list(length=200)

    # ── Transactions ───────────────────────────────────────────────────────────

    async def add_transaction(self, user_id: int, amount: float, type_: str, note: str = ""):
        await self.transactions.insert_one({
            "user_id":    user_id,
            "amount":     amount,
            "type":       type_,
            "note":       note,
            "created_at": self._now(),
        })

    async def get_transactions(self, user_id: int) -> list:
        cursor = self.transactions.find({"user_id": user_id}).sort("_id", -1)
        return await cursor.to_list(length=500)

    # ── Server 3 Accounts ──────────────────────────────────────────────────────

    async def get_s3_accounts(self) -> list:
        cursor = self.s3_accounts.find({}).sort("_id", 1)
        return await cursor.to_list(length=1000)

    async def get_s3_account(self, acc_id: int) -> dict | None:
        return await self.s3_accounts.find_one({"id": acc_id})

    async def add_s3_account(self, label: str, price: float, flag: str,
                              credentials: str, details: str = "", meta: dict = None):
        seq = await self._next_id("s3_accounts")
        doc = {
            "id":          seq,
            "label":       label,
            "price":       price,
            "flag":        flag,
            "credentials": credentials,
            "details":     details,
            "created_at":  self._now(),
        }
        if meta:
            doc.update(meta)
        await self.s3_accounts.insert_one(doc)
        return seq

    async def claim_s3_account(self, acc_id: int) -> dict | None:
        """Atomically take an S3 account out of stock (only one buyer can win)."""
        return await self.s3_accounts.find_one_and_delete({"id": acc_id})

    async def restore_s3_account(self, doc: dict):
        try:
            await self.s3_accounts.insert_one(doc)
        except Exception:
            logger.exception("could not restore S3 account %s", doc.get("id"))

    async def remove_s3_account(self, acc_id: int):
        await self.s3_accounts.delete_one({"id": acc_id})

    # ── Deposits (manual payment requests) ────────────────────────────────────

    async def add_deposit_request(self, user_id: int, amount: float, reference: str) -> int:
        seq = await self._next_id("deposits")
        await self.deposits.insert_one({
            "id": seq, "user_id": user_id, "amount": amount, "reference": reference,
            "status": "pending", "created_at": self._now(), "resolved_at": "",
        })
        return seq

    async def get_deposit(self, dep_id: int) -> dict | None:
        return await self.deposits.find_one({"id": dep_id})

    async def list_deposits(self, status: str = "pending", page: int = 0, per_page: int = 5) -> tuple[list, int]:
        query = {"status": status} if status else {}
        total = await self.deposits.count_documents(query)
        cursor = self.deposits.find(query).sort("_id", -1).skip(page * per_page).limit(per_page)
        docs = await cursor.to_list(length=per_page)
        return docs, total

    async def resolve_deposit(self, dep_id: int, status: str) -> dict | None:
        """Atomic: only resolves a still-pending request, returns the updated doc or None if already handled."""
        return await self.deposits.find_one_and_update(
            {"id": dep_id, "status": "pending"},
            {"$set": {"status": status, "resolved_at": self._now()}},
            return_document=ReturnDocument.AFTER,
        )

    # ── Stats ──────────────────────────────────────────────────────────────────

    async def get_stats(self) -> dict:
        total_users  = await self.users.count_documents({})
        total_orders = await self.orders.count_documents({})
        s3_stock     = await self.s3_accounts.count_documents({})
        pending_deposits = await self.deposits.count_documents({"status": "pending"})
        pipeline = [
            {"$match": {"type": "purchase"}},
            {"$group": {"_id": None, "total": {"$sum": "$amount"}}}
        ]
        rev_cursor = self.transactions.aggregate(pipeline)
        rev_docs   = await rev_cursor.to_list(length=1)
        revenue    = rev_docs[0]["total"] if rev_docs else 0.0
        return {
            "total_users":   total_users,
            "total_orders":  total_orders,
            "total_revenue": revenue,
            "s3_stock":      s3_stock,
            "pending_deposits": pending_deposits,
        }
