"""Stable, machine-readable errors for the Solana trading boundary."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional


_SAFE_ROUTER_NAMES = frozenset({"dflow", "iris", "jupiterz", "metis", "okx"})
_SAFE_EXECUTION_STATUSES = {
    "success": "Success",
    "pending": "Pending",
    "failed": "Failed",
    "error": "Failed",
}
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_SAFE_TRANSACTION = re.compile(r"^[A-Za-z0-9+/=_-]{16,100000}$")
_SAFE_ASSET = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_SAFE_ROUTE_REASONS = frozenset({
    "native_sol", "token_program", "referral_fee", "router", "swap_mode",
    "transaction_version", "route_instruction", "dex_variant", "account_setup",
    "extra_instruction", "execution_risk",
})

_PUBLIC_POLICY_CODES = frozenset({
    "AMOUNT_INVALID",
    "BELOW_GASLESS_MINIMUM",
    "EXECUTION_AUDIT_UNAVAILABLE",
    "EXECUTION_RISK_BLOCKED",
    "INSUFFICIENT_INPUT_BALANCE",
    "INSUFFICIENT_NATIVE_FEE",
    "INSUFFICIENT_SOL_RESERVE",
    "INVALID_QUOTE_PRICE_IMPACT",
    "INVALID_QUOTE_USD_VALUE",
    "JUPITER_ORDER_REJECTED",
    "JUPITER_QUOTES_UNAVAILABLE",
    "MISSING_TOKEN_ACCOUNT",
    "NETWORK_FEE_LIMIT_EXCEEDED",
    "ORDER_VALUE_LIMIT_EXCEEDED",
    "PREPARE_DISABLED",
    "PRICE_IMPACT_TOO_HIGH",
    "QUOTE_UNAVAILABLE",
    "RECONCILE_DISABLED",
    "REQUEST_INVALID",
    "SEMANTIC_VALIDATION_UNAVAILABLE",
    "SIGNED_TRANSACTION_INVALID",
    "SUBMIT_DISABLED",
    "SUBMISSION_WALLET_REQUIRED",
    "TRADING_DISABLED",
    "TRADING_POLICY_ERROR",
    "TRANSACTION_BUILD_FAILED",
    "TRANSACTION_MESSAGE_MISMATCH",
    "TRANSACTION_NOT_READY",
    "TRANSACTION_SIGNATURE_COUNT_MISMATCH",
    "TRANSACTION_POLICY_REJECTED",
    "TRANSACTION_ROUTE_UNSUPPORTED",
    "TRANSACTION_SIMULATION_FAILED",
    "TRANSACTION_REVIEW_EXPIRED",
    "WALLET_TRADING_HALTED",
    "UPSTREAM_RATE_LIMITED",
    "UPSTREAM_TIMEOUT",
    "WALLET_NOT_REQUIRED_SIGNER",
    "WALLET_SIGNATURE_INVALID",
    "WALLET_SIGNATURE_MISSING",
})
_PUBLIC_UPSTREAM_CODES = frozenset({
    "JUPITER_QUOTES_UNAVAILABLE",
    "UPSTREAM_ERROR",
    "UPSTREAM_RATE_LIMITED",
    "UPSTREAM_TIMEOUT",
})
_PUBLIC_POLICY_MESSAGES = {
    "AMOUNT_INVALID": "交易数量无效，请检查后重试",
    "BELOW_GASLESS_MINIMUM": "交易金额低于当前免 Gas 路由的最低限额",
    "EXECUTION_AUDIT_UNAVAILABLE": "执行质量审计暂不可用，请稍后重试",
    "EXECUTION_RISK_BLOCKED": "长尾执行风险过高，已由 CoinGecko Execution Guard 拦截",
    "INSUFFICIENT_INPUT_BALANCE": "输入代币余额不足",
    "INSUFFICIENT_NATIVE_FEE": "SOL 余额不足以支付本次网络费",
    "INSUFFICIENT_SOL_RESERVE": "SOL 可用余额不足以同时支付兑换数量和交易所需费用",
    "INVALID_QUOTE_PRICE_IMPACT": "Jupiter 报价缺少有效的价格影响，请重新报价",
    "INVALID_QUOTE_USD_VALUE": "Jupiter 报价缺少有效的美元输入金额，请重新报价",
    "JUPITER_ORDER_REJECTED": "Jupiter 暂时无法准备这笔交易",
    "JUPITER_QUOTES_UNAVAILABLE": "Jupiter 暂时无法生成可执行报价",
    "MISSING_TOKEN_ACCOUNT": "缺少交易所需的代币账户",
    "NETWORK_FEE_LIMIT_EXCEEDED": "当前路线的网络费超过系统上限，请稍后重新获取报价",
    "ORDER_VALUE_LIMIT_EXCEEDED": "交易金额超过当前单笔限额",
    "PREPARE_DISABLED": "交易准备阶段暂时停用，请稍后重试",
    "PRICE_IMPACT_TOO_HIGH": "价格影响超过当前风控上限",
    "QUOTE_UNAVAILABLE": "Jupiter 暂时无法为这笔兑换生成可执行报价",
    "RECONCILE_DISABLED": "交易链上核对阶段暂时停用，请稍后重试",
    "REQUEST_INVALID": "请求参数无效，请检查后重试",
    "SEMANTIC_VALIDATION_UNAVAILABLE": "交易提交暂不可用：独立交易指令语义校验尚未完成",
    "SIGNED_TRANSACTION_INVALID": "已签名交易格式无效",
    "SUBMIT_DISABLED": "交易提交阶段暂时停用，请稍后重试",
    "SUBMISSION_WALLET_REQUIRED": "连接钱包后才能检查当前路线是否可交易",
    "TRADING_DISABLED": "Solana 交易已由风控开关暂停",
    "TRADING_POLICY_ERROR": "交易请求无法处理，请检查后重试",
    "TRANSACTION_BUILD_FAILED": "暂时无法构建可签名交易",
    "TRANSACTION_MESSAGE_MISMATCH": "已签名交易与已审核交易不一致",
    "TRANSACTION_NOT_READY": "Jupiter 暂时未返回可签名交易，请重新获取报价",
    "TRANSACTION_SIGNATURE_COUNT_MISMATCH": "交易签名数量与要求不一致",
    "TRANSACTION_POLICY_REJECTED": "交易内容未通过独立校验，请重新获取报价",
    "TRANSACTION_ROUTE_UNSUPPORTED": "该路由暂未通过交易校验支持，当前仅可查看报价",
    "TRANSACTION_SIMULATION_FAILED": "链上模拟未通过，请刷新报价后重试",
    "TRANSACTION_REVIEW_EXPIRED": "已审核交易已过期，请重新准备",
    "WALLET_TRADING_HALTED": "上一笔交易结果核对异常，已暂停该钱包的后续交易",
    "UPSTREAM_RATE_LIMITED": "上游服务请求过于频繁，请稍后重试",
    "UPSTREAM_TIMEOUT": "报价服务响应超时，请稍后重新获取报价",
    "WALLET_NOT_REQUIRED_SIGNER": "当前钱包不是该交易的必需签名者",
    "WALLET_SIGNATURE_INVALID": "钱包签名校验失败",
    "WALLET_SIGNATURE_MISSING": "交易中缺少当前钱包的签名",
}

_INTENT_ERROR_MESSAGES = {
    "transaction_expired": "交易已过期，链上未找到成交记录，本次兑换未完成。可以重新获取报价。",
    "transaction_review_missing": "旧交易缺少独立审核记录，需要人工核对",
    "chain_execution_failed": "链上交易执行失败，请检查钱包中的交易详情",
    "execute_transport_error": "交易提交状态暂时无法确认，请稍后核对",
    "execution_failed": "交易提交失败，请检查余额、网络费后重试",
    "signature_not_found": "链上暂未找到该签名，请稍后再次核对",
    "signature_unavailable": "尚未取得链上签名，无法自动确认是否广播",
}


def safe_jupiter_router(value: Any) -> str | None:
    """Return only a documented router label; never echo arbitrary provider text."""

    router = str(value or "").strip().lower()
    return router if router in _SAFE_ROUTER_NAMES else None


def safe_provider_request_id(value: Any) -> str | None:
    request_id = str(value or "").strip()
    return request_id if _SAFE_REQUEST_ID.fullmatch(request_id) else None


def safe_execution_signature(value: Any) -> str | None:
    signature = str(value or "").strip()
    return signature if _SAFE_IDENTIFIER.fullmatch(signature) else None


def safe_encoded_transaction(value: Any) -> str | None:
    transaction = str(value or "").strip()
    return transaction if _SAFE_TRANSACTION.fullmatch(transaction) else None


def public_policy_code(value: Any) -> str:
    code = str(value or "").strip()
    return code if code in _PUBLIC_POLICY_CODES else "TRADING_POLICY_ERROR"


def public_policy_message(code: Any) -> str:
    return _PUBLIC_POLICY_MESSAGES[public_policy_code(code)]


def public_upstream_code(value: Any) -> str:
    code = str(value or "").strip()
    return code if code in _PUBLIC_UPSTREAM_CODES else "UPSTREAM_ERROR"


def stable_intent_error(
    code: Any,
    *,
    default_code: str = "execution_failed",
) -> tuple[str, str]:
    """Map any provider/chain error to one stable persisted code and message."""

    normalized = str(code or "").strip()
    if normalized not in _INTENT_ERROR_MESSAGES:
        normalized = default_code
    return normalized, _INTENT_ERROR_MESSAGES[normalized]


def sanitize_execute_result(result: Any) -> Dict[str, Any]:
    """Reduce a provider execution payload to fields safe to persist or return."""

    if not isinstance(result, dict):
        return {"status": "Unknown"}

    status = _SAFE_EXECUTION_STATUSES.get(
        str(result.get("status") or "").strip().lower(),
        "Unknown",
    )
    cleaned: Dict[str, Any] = {"status": status}

    signature = safe_execution_signature(result.get("signature"))
    if signature:
        cleaned["signature"] = signature

    for key in ("totalInputAmount", "totalOutputAmount"):
        amount = _safe_nonnegative_decimal(result.get(key))
        if amount is not None:
            cleaned[key] = amount

    if status == "Failed":
        error_code, error_message = stable_intent_error("execution_failed")
        cleaned["errorCode"] = error_code
        cleaned["error"] = error_message
    return cleaned


def sanitize_order_for_storage(order: Any) -> Dict[str, Any]:
    """Persist only fields needed to validate/replay the exact prepared order."""

    if not isinstance(order, dict):
        return {}
    cleaned: Dict[str, Any] = {}
    transaction = safe_encoded_transaction(order.get("transaction"))
    if transaction:
        cleaned["transaction"] = transaction
    try:
        block_height = int(order.get("lastValidBlockHeight"))
    except (TypeError, ValueError, OverflowError):
        block_height = None
    if block_height is not None and block_height >= 0:
        cleaned["lastValidBlockHeight"] = block_height
    return cleaned


def public_error_details(details: Any) -> Dict[str, Any]:
    """Whitelist structured recovery hints exposed through the HTTP API."""

    if not isinstance(details, dict):
        return {}
    cleaned: Dict[str, Any] = {}
    provider = str(details.get("provider") or "").strip().lower()
    if provider in {"jupiter", "solana_rpc"}:
        cleaned["provider"] = provider
    asset = str(details.get("asset") or "").strip()
    if _SAFE_ASSET.fullmatch(asset):
        cleaned["asset"] = asset
    for key in ("requested", "available", "suggested_amount", "required_estimate"):
        amount = _safe_nonnegative_decimal(details.get(key))
        if amount is not None:
            cleaned[key] = amount
    if isinstance(details.get("can_adjust_amount"), bool):
        cleaned["can_adjust_amount"] = details["can_adjust_amount"]
    route_reason = details.get("route_reason")
    if isinstance(route_reason, str) and route_reason in _SAFE_ROUTE_REASONS:
        cleaned["route_reason"] = route_reason
    operation = str(details.get("operation") or "").strip().lower()
    if operation in {"discovery", "preview", "prepare", "execute", "reconcile"}:
        cleaned["operation"] = operation
    timeout = details.get("timeout_seconds")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and 0 < float(timeout) <= 60:
        cleaned["timeout_seconds"] = timeout
    field = str(details.get("field") or "").strip()
    if field in {"amount", "input_mint", "output_mint", "slippage_bps", "request_id"}:
        cleaned["field"] = field
    return cleaned


def _safe_nonnegative_decimal(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not number.is_finite() or number < 0:
        return None
    rendered = format(number, "f")
    if len(rendered) > 96:
        return None
    return rendered


class TradingPolicyError(ValueError):
    """A user-recoverable or policy error with a stable public code."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TRADING_POLICY_ERROR",
        details: Optional[Dict[str, Any]] = None,
        retryable: bool = False,
        http_status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}
        self.retryable = retryable
        self.http_status = http_status


def jupiter_order_error(quote: Dict[str, Any], *, input_asset: str = "") -> TradingPolicyError:
    """Translate router-specific Jupiter order errors into stable app errors."""

    raw_code = quote.get("errorCode")
    diagnostic = str(
        quote.get("errorMessage")
        or quote.get("error")
        or raw_code
        or "Jupiter 无法准备交易"
    )
    router = safe_jupiter_router(quote.get("router"))
    try:
        numeric_code = int(raw_code)
    except (TypeError, ValueError):
        numeric_code = None

    details: Dict[str, Any] = {
        "provider": "jupiter",
    }
    if input_asset:
        details["asset"] = input_asset

    if numeric_code == 1:
        return TradingPolicyError(
            "输入代币余额不足",
            code="INSUFFICIENT_INPUT_BALANCE",
            details=details,
        )
    if numeric_code == 2 and router != "jupiterz":
        return TradingPolicyError(
            "SOL 余额不足以支付本次网络费",
            code="INSUFFICIENT_NATIVE_FEE",
            details={**details, "asset": "SOL"},
        )
    if numeric_code == 2:
        return TradingPolicyError("缺少交易所需的代币账户", code="MISSING_TOKEN_ACCOUNT", details=details)
    if numeric_code == 3 and router != "jupiterz":
        return TradingPolicyError(
            "交易金额低于当前免 Gas 路由的最低限额",
            code="BELOW_GASLESS_MINIMUM",
            details=details,
        )
    if numeric_code == 3:
        return TradingPolicyError("暂时无法构建可签名交易", code="TRANSACTION_BUILD_FAILED", details=details)
    if "too many requests" in diagnostic.lower() or str(raw_code) == "429":
        return TradingPolicyError(
            "Jupiter 当前请求较多，请稍后重试",
            code="UPSTREAM_RATE_LIMITED",
            details=details,
            retryable=True,
            http_status=429,
        )
    if "failed to get quotes" in diagnostic.lower():
        return TradingPolicyError(
            "Jupiter 暂时无法生成可执行报价",
            code="JUPITER_QUOTES_UNAVAILABLE",
            details=details,
            retryable=True,
        )
    return TradingPolicyError(
        "Jupiter 暂时无法准备这笔交易",
        code="JUPITER_ORDER_REJECTED",
        details=details,
        retryable=True,
    )
