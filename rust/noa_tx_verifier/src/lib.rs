//! Native Rust binary verifier for Noa Solana transactions.
//!
//! Zero-unsafe, zero-external-crypto-dependency binary parsers exposed to Python via PyO3:
//! - `parse_token2022_tlv`: SPL Token-2022 TLV extension decoder
//! - `parse_token_account`: SPL Token / Token-2022 account parser
//! - `decode_jupiter_route_v2`: Jupiter v2 `shared_accounts_route_v2` / `route_v2` decoder
//! - `verify_v0_envelope`: Solana v0 VersionedTransaction header & SHA-256 digest check

#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::fmt::Write as _;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

const ROUTE_DISCRIMINATOR: [u8; 8] = [0xd1, 0x98, 0x53, 0x93, 0x7c, 0xfe, 0xd8, 0xe9];
const DIRECT_ROUTE_DISCRIMINATOR: [u8; 8] = [0xbb, 0x64, 0xfa, 0xcc, 0x31, 0xc4, 0xaf, 0x14];
const MAX_TX_BYTES: usize = 1232;

const BASE58_ALPHABET: &[u8; 58] =
    b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

/// Pure-Rust Bitcoin/Solana Base58 encoder (exact byte parity with `bs58`).
pub fn base58_encode(input: &[u8]) -> String {
    let leading_zeros = input.iter().take_while(|&&b| b == 0).count();
    let capacity = ((input.len() - leading_zeros) * 138 / 100) + 1;
    let mut digits = vec![0u8; capacity];
    let mut length = 0usize;

    for &byte in &input[leading_zeros..] {
        let mut carry = byte as u32;
        let mut i = 0usize;
        for slot in digits.iter_mut().rev() {
            if carry == 0 && i >= length {
                break;
            }
            carry += 256 * (*slot as u32);
            *slot = (carry % 58) as u8;
            carry /= 58;
            i += 1;
        }
        length = i;
    }

    let first_non_zero = digits
        .iter()
        .position(|&d| d != 0)
        .unwrap_or(digits.len());
    let mut out = String::with_capacity(leading_zeros + (digits.len() - first_non_zero));
    for _ in 0..leading_zeros {
        out.push('1');
    }
    for &d in &digits[first_non_zero..] {
        out.push(BASE58_ALPHABET[d as usize] as char);
    }
    out
}

/// Pure-Rust FIPS 180-4 SHA-256 implementation (verified against NIST vectors).
pub fn sha256_digest(input: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];

    let bit_len = (input.len() as u64).wrapping_mul(8);
    let mut padded = Vec::with_capacity(input.len() + 72);
    padded.extend_from_slice(input);
    padded.push(0x80);
    while (padded.len() % 64) != 56 {
        padded.push(0);
    }
    padded.extend_from_slice(&bit_len.to_be_bytes());

    let mut w = [0u32; 64];
    for chunk in padded.chunks_exact(64) {
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[4 * i],
                chunk[4 * i + 1],
                chunk[4 * i + 2],
                chunk[4 * i + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);

            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }

    let mut out = [0u8; 32];
    for (idx, word) in h.iter().enumerate() {
        out[idx * 4..idx * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct DexVariantSpec {
    variant: u8,
    label: &'static str,
    program: &'static str,
    has_bool: bool,
    option_remaining_info: bool,
    direct_remaining_info: bool,
    extended: bool,
}

const DEX_SPECS: &[DexVariantSpec] = &[
    // Baseline audited Metis allowlist (matches semantic_validation.DEX_VARIANTS)
    DexVariantSpec {
        variant: 17,
        label: "Whirlpool",
        program: "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
        has_bool: true,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: false,
    },
    DexVariantSpec {
        variant: 38,
        label: "Meteora DLMM",
        program: "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: false,
    },
    DexVariantSpec {
        variant: 47,
        label: "Whirlpool",
        program: "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
        has_bool: true,
        option_remaining_info: true,
        direct_remaining_info: false,
        extended: false,
    },
    DexVariantSpec {
        variant: 75,
        label: "Meteora DLMM",
        program: "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: true,
        extended: false,
    },
    DexVariantSpec {
        variant: 108,
        label: "Meteora DAMM v2",
        program: "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: false,
    },
    DexVariantSpec {
        variant: 141,
        label: "BisonFi",
        program: "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi",
        has_bool: true,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: false,
    },
    DexVariantSpec {
        variant: 177,
        label: "BisonFi",
        program: "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi",
        has_bool: true,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: false,
    },
    // Opt-in extended Solana DEX variants (activated only when allow_extended_dexes=true)
    DexVariantSpec {
        variant: 4,
        label: "Raydium",
        program: "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
    DexVariantSpec {
        variant: 20,
        label: "Lifinity V2",
        program: "2wT8Yq49kHgDzXuPxZSaeLaH1qbmGXtEyPy64bL7aD3c",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
    DexVariantSpec {
        variant: 29,
        label: "Phoenix",
        program: "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY",
        has_bool: true,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
    DexVariantSpec {
        variant: 32,
        label: "Raydium CLMM",
        program: "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
    DexVariantSpec {
        variant: 66,
        label: "Raydium CP",
        program: "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C",
        has_bool: false,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
    DexVariantSpec {
        variant: 100,
        label: "Pump.fun Amm",
        program: "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA",
        has_bool: true,
        option_remaining_info: false,
        direct_remaining_info: false,
        extended: true,
    },
];

fn lookup_dex_spec(variant: u8, allow_extended: bool) -> Option<&'static DexVariantSpec> {
    DEX_SPECS
        .iter()
        .find(|spec| spec.variant == variant && (!spec.extended || allow_extended))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedRouteStep {
    pub variant: u8,
    pub label: &'static str,
    pub program: &'static str,
    pub bps: u16,
    pub input_index: u8,
    pub output_index: u8,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedRoute {
    pub shared: bool,
    pub authority_id: Option<u8>,
    pub amount: u64,
    pub out_amount: u64,
    pub slippage_bps: u16,
    pub fee_bps: u16,
    pub positive_fee_bps: u16,
    pub steps: Vec<DecodedRouteStep>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedEnvelope {
    pub message_hash_hex: String,
    pub num_required_signatures: u8,
    pub num_readonly_signed: u8,
    pub num_readonly_unsigned: u8,
    pub fee_payer: String,
}

/// Core pure-Rust Token-2022 TLV parser (testable without Python runtime).
pub fn parse_token2022_tlv_core(
    raw: &[u8],
    account_type: u8,
    base_size: usize,
) -> Result<HashMap<u16, Vec<u8>>, String> {
    if raw.len() == base_size {
        return Ok(HashMap::new());
    }
    if raw.len() < 166 || raw.len() == 355 || raw[165] != account_type {
        return Err("INVALID_TLV_HEADER".to_string());
    }
    if base_size > 165 || raw[base_size..165].iter().any(|&b| b != 0) {
        return Err("INVALID_TLV_PADDING".to_string());
    }
    let mut extensions = HashMap::new();
    let mut cursor = 166usize;
    while cursor < raw.len() {
        if raw[cursor..].iter().all(|&b| b == 0) {
            break;
        }
        if cursor + 4 > raw.len() {
            return Err("TRUNCATED_TLV_ENTRY".to_string());
        }
        let kind = u16::from_le_bytes([raw[cursor], raw[cursor + 1]]);
        let size = u16::from_le_bytes([raw[cursor + 2], raw[cursor + 3]]) as usize;
        cursor += 4;
        if kind == 0 || extensions.contains_key(&kind) || cursor + size > raw.len() {
            return Err("INVALID_TLV_ENTRY".to_string());
        }
        extensions.insert(kind, raw[cursor..cursor + size].to_vec());
        cursor += size;
    }
    Ok(extensions)
}

/// Core pure-Rust SPL Token / Token-2022 account parser.
pub fn parse_token_account_core(
    raw: &[u8],
    is_token2022: bool,
) -> Result<(String, String, u64, HashMap<u16, Vec<u8>>), String> {
    if raw.len() < 165 || raw[108] != 1 {
        return Err("INVALID_TOKEN_ACCOUNT_STATE".to_string());
    }
    let extensions = if is_token2022 {
        let ext = parse_token2022_tlv_core(raw, 2, 165)?;
        if raw[109..113] != [0, 0, 0, 0] {
            return Err("UNSUPPORTED_NATIVE_TOKEN2022".to_string());
        }
        ext
    } else {
        if raw.len() != 165 {
            return Err("INVALID_CLASSIC_TOKEN_ACCOUNT_LEN".to_string());
        }
        HashMap::new()
    };
    if raw[72..76] != [0, 0, 0, 0] || raw[129..133] != [0, 0, 0, 0] {
        return Err("UNSUPPORTED_DELEGATE_OR_CLOSE_AUTHORITY".to_string());
    }
    let mint = base58_encode(&raw[0..32]);
    let owner = base58_encode(&raw[32..64]);
    let amount = u64::from_le_bytes(
        raw[64..72]
            .try_into()
            .map_err(|_| "INVALID_AMOUNT".to_string())?,
    );
    Ok((mint, owner, amount, extensions))
}

fn read_u16_le(data: &[u8], cursor: &mut usize) -> Result<u16, String> {
    if *cursor + 2 > data.len() {
        return Err("MALFORMED_ROUTE".to_string());
    }
    let val = u16::from_le_bytes([data[*cursor], data[*cursor + 1]]);
    *cursor += 2;
    Ok(val)
}

fn read_u32_le(data: &[u8], cursor: &mut usize) -> Result<u32, String> {
    if *cursor + 4 > data.len() {
        return Err("MALFORMED_ROUTE".to_string());
    }
    let val = u32::from_le_bytes([
        data[*cursor],
        data[*cursor + 1],
        data[*cursor + 2],
        data[*cursor + 3],
    ]);
    *cursor += 4;
    Ok(val)
}

fn read_u64_le(data: &[u8], cursor: &mut usize) -> Result<u64, String> {
    if *cursor + 8 > data.len() {
        return Err("MALFORMED_ROUTE".to_string());
    }
    let bytes: [u8; 8] = data[*cursor..*cursor + 8]
        .try_into()
        .map_err(|_| "MALFORMED_ROUTE".to_string())?;
    *cursor += 8;
    Ok(u64::from_le_bytes(bytes))
}

/// Core pure-Rust Jupiter v2 route instruction decoder.
pub fn decode_jupiter_route_v2_core(
    data: &[u8],
    allow_extended_dexes: bool,
) -> Result<DecodedRoute, String> {
    if data.len() < 34 {
        return Err("UNSUPPORTED_ROUTE_INSTRUCTION".to_string());
    }
    let disc = &data[0..8];
    let shared = if disc == ROUTE_DISCRIMINATOR {
        true
    } else if disc == DIRECT_ROUTE_DISCRIMINATOR {
        false
    } else {
        return Err("UNSUPPORTED_ROUTE_INSTRUCTION".to_string());
    };

    let (authority_id, mut cursor) = if shared {
        if data.len() < 35 {
            return Err("MALFORMED_ROUTE".to_string());
        }
        (Some(data[8]), 9usize)
    } else {
        (None, 8usize)
    };

    let amount = read_u64_le(data, &mut cursor)?;
    let out_amount = read_u64_le(data, &mut cursor)?;
    let slippage_bps = read_u16_le(data, &mut cursor)?;
    let fee_bps = read_u16_le(data, &mut cursor)?;
    let positive_fee_bps = read_u16_le(data, &mut cursor)?;
    let count = read_u32_le(data, &mut cursor)? as usize;

    if count == 0 || count > 8 {
        return Err("MALFORMED_ROUTE".to_string());
    }
    if !shared && count != 1 {
        return Err("UNSUPPORTED_ROUTE_INSTRUCTION".to_string());
    }

    let mut steps = Vec::with_capacity(count);
    for step_idx in 0..count {
        if cursor >= data.len() {
            return Err("MALFORMED_ROUTE".to_string());
        }
        let variant = data[cursor];
        cursor += 1;
        let Some(spec) = lookup_dex_spec(variant, allow_extended_dexes) else {
            return Err(format!("UNSUPPORTED_VARIANT:{step_idx}:{variant}"));
        };
        if spec.has_bool {
            if cursor >= data.len() || (data[cursor] != 0 && data[cursor] != 1) {
                return Err("MALFORMED_ROUTE".to_string());
            }
            cursor += 1;
        }
        let mut remaining_info = spec.direct_remaining_info;
        if spec.option_remaining_info {
            if cursor >= data.len() || (data[cursor] != 0 && data[cursor] != 1) {
                return Err("MALFORMED_ROUTE".to_string());
            }
            remaining_info = data[cursor] == 1;
            cursor += 1;
        }
        if remaining_info {
            let slices = read_u32_le(data, &mut cursor)?;
            if slices != 0 {
                return Err(format!(
                    "UNSUPPORTED_REMAINING_ACCOUNTS:{step_idx}:{variant}"
                ));
            }
        }
        let bps = read_u16_le(data, &mut cursor)?;
        if cursor + 2 > data.len() {
            return Err("MALFORMED_ROUTE".to_string());
        }
        let input_index = data[cursor];
        let output_index = data[cursor + 1];
        cursor += 2;
        if bps == 0 || bps > 10_000 || input_index == output_index {
            return Err("MALFORMED_ROUTE".to_string());
        }
        steps.push(DecodedRouteStep {
            variant,
            label: spec.label,
            program: spec.program,
            bps,
            input_index,
            output_index,
        });
    }

    if cursor != data.len() {
        return Err("MALFORMED_ROUTE".to_string());
    }

    Ok(DecodedRoute {
        shared,
        authority_id,
        amount,
        out_amount,
        slippage_bps,
        fee_bps,
        positive_fee_bps,
        steps,
    })
}

fn read_short_u16(data: &[u8], cursor: &mut usize) -> Result<usize, String> {
    let mut val: usize = 0;
    let mut shift: u32 = 0;
    for byte_idx in 0..3 {
        if *cursor >= data.len() {
            return Err("INVALID_SHORT_U16".to_string());
        }
        let byte = data[*cursor];
        *cursor += 1;
        if byte_idx == 2 && (byte & 0xfc) != 0 {
            return Err("INVALID_SHORT_U16".to_string());
        }
        val |= ((byte & 0x7f) as usize) << shift;
        if (byte & 0x80) == 0 {
            return Ok(val);
        }
        shift += 7;
    }
    Err("INVALID_SHORT_U16".to_string())
}

/// Core pure-Rust Solana v0 VersionedTransaction envelope verifier.
pub fn verify_v0_envelope_core(raw: &[u8]) -> Result<DecodedEnvelope, String> {
    if raw.is_empty() || raw.len() > MAX_TX_BYTES {
        return Err("TX_SIZE_INVALID".to_string());
    }
    let mut cursor = 0usize;
    let sig_count = read_short_u16(raw, &mut cursor)?;
    if sig_count != 1 {
        return Err("TX_SIGNATURE_COUNT_INVALID".to_string());
    }
    if cursor + 64 > raw.len() {
        return Err("TX_SIGNATURE_TRUNCATED".to_string());
    }
    if raw[cursor..cursor + 64].iter().any(|&b| b != 0) {
        return Err("TX_SIGNATURE_NOT_EMPTY".to_string());
    }
    cursor += 64;
    if cursor >= raw.len() {
        return Err("TX_MESSAGE_EMPTY".to_string());
    }
    let message_bytes = &raw[cursor..];
    if message_bytes[0] != 0x80 {
        return Err("TX_NOT_VERSION_0".to_string());
    }
    if message_bytes.len() < 4 {
        return Err("TX_HEADER_TRUNCATED".to_string());
    }
    let num_required_signatures = message_bytes[1];
    let num_readonly_signed = message_bytes[2];
    let num_readonly_unsigned = message_bytes[3];
    if num_required_signatures != 1 || num_readonly_signed != 0 {
        return Err("TX_HEADER_POLICY_REJECTED".to_string());
    }
    let mut msg_cursor = 4usize;
    let key_count = read_short_u16(message_bytes, &mut msg_cursor)?;
    if key_count == 0 || msg_cursor + 32 > message_bytes.len() {
        return Err("TX_ACCOUNT_KEYS_INVALID".to_string());
    }
    let fee_payer = base58_encode(&message_bytes[msg_cursor..msg_cursor + 32]);
    let digest = sha256_digest(message_bytes);
    let mut hash_hex = String::with_capacity(64);
    for byte in digest {
        let _ = write!(&mut hash_hex, "{byte:02x}");
    }
    Ok(DecodedEnvelope {
        message_hash_hex: hash_hex,
        num_required_signatures,
        num_readonly_signed,
        num_readonly_unsigned,
        fee_payer,
    })
}

#[pyfunction]
fn backend_info(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let info = PyDict::new(py);
    let baseline = DEX_SPECS.iter().filter(|s| !s.extended).count();
    let extended = DEX_SPECS.iter().filter(|s| s.extended).count();
    info.set_item("engine", "rust")?;
    info.set_item("crate_version", env!("CARGO_PKG_VERSION"))?;
    info.set_item("baseline_dex_variants", baseline)?;
    info.set_item("extended_dex_variants", extended)?;
    Ok(info.unbind())
}

#[pyfunction]
fn parse_token2022_tlv<'py>(
    py: Python<'py>,
    raw: &[u8],
    account_type: u8,
    base_size: usize,
) -> PyResult<Py<PyDict>> {
    let parsed = parse_token2022_tlv_core(raw, account_type, base_size)
        .map_err(PyValueError::new_err)?;
    let out = PyDict::new(py);
    for (kind, payload) in parsed {
        out.set_item(kind, PyBytes::new(py, &payload))?;
    }
    Ok(out.unbind())
}

#[pyfunction]
fn parse_token_account<'py>(
    py: Python<'py>,
    raw: &[u8],
    is_token2022: bool,
) -> PyResult<(String, String, u64, Py<PyDict>)> {
    let (mint, owner, amount, extensions) =
        parse_token_account_core(raw, is_token2022).map_err(PyValueError::new_err)?;
    let out = PyDict::new(py);
    for (kind, payload) in extensions {
        out.set_item(kind, PyBytes::new(py, &payload))?;
    }
    Ok((mint, owner, amount, out.unbind()))
}

#[pyfunction]
#[pyo3(signature = (data, allow_extended_dexes=false))]
fn decode_jupiter_route_v2<'py>(
    py: Python<'py>,
    data: &[u8],
    allow_extended_dexes: bool,
) -> PyResult<Py<PyDict>> {
    let decoded = decode_jupiter_route_v2_core(data, allow_extended_dexes)
        .map_err(PyValueError::new_err)?;
    let out = PyDict::new(py);
    out.set_item("shared", decoded.shared)?;
    out.set_item("authority_id", decoded.authority_id)?;
    out.set_item("amount", decoded.amount)?;
    out.set_item("out_amount", decoded.out_amount)?;
    out.set_item("slippage_bps", decoded.slippage_bps)?;
    out.set_item("fee_bps", decoded.fee_bps)?;
    out.set_item("positive_fee_bps", decoded.positive_fee_bps)?;
    let steps = PyList::empty(py);
    for step in decoded.steps {
        let row = PyDict::new(py);
        row.set_item("variant", step.variant)?;
        row.set_item("label", step.label)?;
        row.set_item("program", step.program)?;
        row.set_item("bps", step.bps)?;
        row.set_item("input_index", step.input_index)?;
        row.set_item("output_index", step.output_index)?;
        steps.append(row)?;
    }
    out.set_item("steps", steps)?;
    Ok(out.unbind())
}

#[pyfunction]
fn verify_v0_envelope(raw: &[u8]) -> PyResult<(String, u8, u8, u8, String)> {
    let env = verify_v0_envelope_core(raw).map_err(PyValueError::new_err)?;
    Ok((
        env.message_hash_hex,
        env.num_required_signatures,
        env.num_readonly_signed,
        env.num_readonly_unsigned,
        env.fee_payer,
    ))
}

#[pymodule]
fn noa_tx_verifier(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(backend_info, m)?)?;
    m.add_function(wrap_pyfunction!(parse_token2022_tlv, m)?)?;
    m.add_function(wrap_pyfunction!(parse_token_account, m)?)?;
    m.add_function(wrap_pyfunction!(decode_jupiter_route_v2, m)?)?;
    m.add_function(wrap_pyfunction!(verify_v0_envelope, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_nist_vectors() {
        let empty = sha256_digest(b"");
        let mut hex = String::new();
        for b in empty {
            let _ = write!(&mut hex, "{b:02x}");
        }
        assert_eq!(
            hex,
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );

        let abc = sha256_digest(b"abc");
        let mut abc_hex = String::new();
        for b in abc {
            let _ = write!(&mut abc_hex, "{b:02x}");
        }
        assert_eq!(
            abc_hex,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn base58_matches_solana_system_and_token_ids() {
        assert_eq!(base58_encode(&[0u8; 32]), "11111111111111111111111111111111");
        assert_eq!(base58_encode(b"hello world"), "StV1DL6CwTryKyV");
    }

    #[test]
    fn tlv_empty_base_size_ok() {
        let raw = vec![0u8; 165];
        let ext = parse_token2022_tlv_core(&raw, 2, 165).expect("base size ok");
        assert!(ext.is_empty());
    }

    #[test]
    fn tlv_parses_immutable_owner_and_memo_transfer() {
        let mut raw = vec![0u8; 166];
        raw[165] = 2; // Account type
        raw.extend_from_slice(&7u16.to_le_bytes());
        raw.extend_from_slice(&0u16.to_le_bytes());
        raw.extend_from_slice(&15u16.to_le_bytes());
        raw.extend_from_slice(&1u16.to_le_bytes());
        raw.push(0);
        raw.extend_from_slice(&[0u8; 8]);

        let ext = parse_token2022_tlv_core(&raw, 2, 165).expect("valid tlv");
        assert_eq!(ext.len(), 2);
        assert_eq!(ext.get(&7).unwrap(), &Vec::<u8>::new());
        assert_eq!(ext.get(&15).unwrap(), &vec![0u8]);
    }

    #[test]
    fn tlv_rejects_multisig_size_355_and_duplicate_kind() {
        let mut raw_355 = vec![0u8; 355];
        raw_355[165] = 2;
        assert!(parse_token2022_tlv_core(&raw_355, 2, 165).is_err());

        let mut dup = vec![0u8; 166];
        dup[165] = 2;
        dup.extend_from_slice(&7u16.to_le_bytes());
        dup.extend_from_slice(&0u16.to_le_bytes());
        dup.extend_from_slice(&7u16.to_le_bytes());
        dup.extend_from_slice(&0u16.to_le_bytes());
        assert!(parse_token2022_tlv_core(&dup, 2, 165).is_err());
    }

    #[test]
    fn token_account_parses_classic_and_rejects_delegate() {
        let mut raw = vec![0u8; 165];
        raw[0..32].copy_from_slice(&[1u8; 32]);
        raw[32..64].copy_from_slice(&[2u8; 32]);
        raw[64..72].copy_from_slice(&42_000u64.to_le_bytes());
        raw[108] = 1; // initialized

        let (mint, owner, amount, ext) =
            parse_token_account_core(&raw, false).expect("valid token account");
        assert_eq!(mint, base58_encode(&[1u8; 32]));
        assert_eq!(owner, base58_encode(&[2u8; 32]));
        assert_eq!(amount, 42_000);
        assert!(ext.is_empty());

        raw[72] = 1; // delegate present -> fail closed
        assert!(parse_token_account_core(&raw, false).is_err());
    }

    fn build_route(shared: bool, step_bytes: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        if shared {
            out.extend_from_slice(&ROUTE_DISCRIMINATOR);
            out.push(2);
        } else {
            out.extend_from_slice(&DIRECT_ROUTE_DISCRIMINATOR);
        }
        out.extend_from_slice(&1_000_000u64.to_le_bytes());
        out.extend_from_slice(&2_000_000u64.to_le_bytes());
        out.extend_from_slice(&50u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&1u32.to_le_bytes());
        out.extend_from_slice(step_bytes);
        out
    }

    #[test]
    fn decode_route_handles_baseline_and_opt_in_extended_dexes() {
        let mut whirlpool = vec![47u8, 1u8, 1u8];
        whirlpool.extend_from_slice(&0u32.to_le_bytes());
        whirlpool.extend_from_slice(&10_000u16.to_le_bytes());
        whirlpool.extend_from_slice(&[0u8, 1u8]);

        let raw = build_route(true, &whirlpool);
        let decoded = decode_jupiter_route_v2_core(&raw, false).expect("whirlpool v2 ok");
        assert!(decoded.shared);
        assert_eq!(decoded.authority_id, Some(2));
        assert_eq!(decoded.steps.len(), 1);
        assert_eq!(decoded.steps[0].label, "Whirlpool");

        let mut raydium = vec![32u8];
        raydium.extend_from_slice(&10_000u16.to_le_bytes());
        raydium.extend_from_slice(&[0u8, 1u8]);
        let raw_ray = build_route(false, &raydium);
        assert!(decode_jupiter_route_v2_core(&raw_ray, false).is_err());
        let decoded_ray =
            decode_jupiter_route_v2_core(&raw_ray, true).expect("raydium clmm opt-in ok");
        assert_eq!(decoded_ray.steps[0].label, "Raydium CLMM");
    }

    #[test]
    fn verify_v0_envelope_validates_header_and_hash() {
        let mut raw = Vec::new();
        raw.push(1);
        raw.extend_from_slice(&[0u8; 64]);
        raw.push(0x80);
        raw.extend_from_slice(&[1, 0, 2]);
        raw.push(1);
        raw.extend_from_slice(&[9u8; 32]);
        raw.extend_from_slice(&[0u8; 32]);

        let env = verify_v0_envelope_core(&raw).expect("valid v0 envelope");
        assert_eq!(env.num_required_signatures, 1);
        assert_eq!(env.num_readonly_signed, 0);
        assert_eq!(env.num_readonly_unsigned, 2);
        assert_eq!(env.fee_payer, base58_encode(&[9u8; 32]));
        assert_eq!(env.message_hash_hex.len(), 64);

        raw[10] = 1;
        assert!(verify_v0_envelope_core(&raw).is_err());
    }
}
