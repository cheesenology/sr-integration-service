from src.repository.base import BaseRepository, scalar_from_sp_rows

from .models import CallLogEntry, Partner, PartnerAccount


class PartnerAuthRepository(BaseRepository):
    async def find_account(self, code: str) -> PartnerAccount | None:
        rows = await self.call_sp("admin.api_partner__read_by_code", code, cursor=True)
        if not rows:
            return None
        row = rows[0]
        return PartnerAccount(
            client_id=row["client_id"],
            code=row["code"],
            secret_hash=row["secret_hash"],
            is_active=row["is_active"],
            allowed_ips=tuple(row["allowed_ips"]),
            scopes=tuple(row["scopes"]),
        )

    async def save_token(
        self, token_hash: str, client_id: int, scopes: list[str], ttl_seconds: int
    ) -> int:
        rows = await self.call_sp(
            "admin.api_partner_token__issue", token_hash, client_id, scopes, ttl_seconds
        )
        return scalar_from_sp_rows(rows)

    async def find_partner_by_token(self, token_hash: str) -> Partner | None:
        rows = await self.call_sp("admin.api_partner_token__read", token_hash, cursor=True)
        if not rows:
            return None
        row = rows[0]
        return Partner(
            client_id=row["client_id"],
            code=row["code"],
            token_id=row["token_id"],
            allowed_ips=tuple(row["allowed_ips"]),
            scopes=tuple(row["scopes"]),
        )

    async def write_call_log(self, entry: CallLogEntry) -> None:
        await self.call_sp(
            "admin.api_call_log__insert",
            entry.event.value,
            entry.client_id,
            None,  # employee_id: a partner has none
            entry.token_id,
            entry.method,
            entry.path,
            entry.scope,
            entry.status_code,
            entry.ip,
            entry.duration_ms,
            entry.error,
        )
