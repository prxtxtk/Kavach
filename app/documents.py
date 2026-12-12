"""Reference-based document comparison (single-page images).

Two separate questions:
  1. Exact file comparison  - did the file BYTES change? (SHA-256)
  2. Content comparison     - after aligning the later copy onto the trusted original,
                              where do visible pixels differ?
This does NOT verify government issuance or authenticity; it only compares to *your* saved reference.
"""
from __future__ import annotations

import hashlib

import cv2
import numpy as np


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _decode(b: bytes) -> np.ndarray:
    a = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
    if a is None:
        raise ValueError("Not a readable image")
    return a


def compare(ref_bytes: bytes, cand_bytes: bytes, sensitivity: int = 40) -> tuple[dict, bytes | None]:
    res: dict = {"exact": {"reference_sha256": sha256(ref_bytes), "candidate_sha256": sha256(cand_bytes)}}
    res["exact"]["identical_bytes"] = res["exact"]["reference_sha256"] == res["exact"]["candidate_sha256"]
    ref = _decode(ref_bytes)
    cand = _decode(cand_bytes)
    # work at a bounded resolution
    scale = 1600 / max(ref.shape[:2])
    if scale < 1:
        ref = cv2.resize(ref, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    H, W = ref.shape[:2]
    g1 = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    g2 = cv2.cvtColor(cand, cv2.COLOR_BGR2GRAY)

    orb = cv2.ORB_create(5000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    align = {"keypoints_ref": len(k1), "keypoints_candidate": len(k2)}
    if d1 is None or d2 is None or len(k1) < 50 or len(k2) < 50:
        res["align"] = align
        res["verdict"] = "Comparison unreliable"
        res["reason"] = "Too little texture/detail to align the images (blurry, blank or very small)."
        return res, None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d2, d1, k=2)
    good = [m for m, n in (p for p in matches if len(p) == 2) if m.distance < 0.75 * n.distance]
    align["good_matches"] = len(good)
    if len(good) < 30:
        res["align"] = align
        res["verdict"] = "Comparison unreliable"
        res["reason"] = "Could not find enough matching features - is this the same document?"
        return res, None
    src = np.float32([k2[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k1[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    Hm, inl = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    inliers = int(inl.sum()) if inl is not None else 0
    align["inliers"] = inliers
    align["inlier_ratio"] = round(inliers / max(len(good), 1), 2)
    if Hm is None or inliers < 25 or align["inlier_ratio"] < 0.25:
        res["align"] = align
        res["verdict"] = "Comparison unreliable"
        res["reason"] = "Alignment is poor (perspective too strong, low quality, or different document)."
        return res, None
    warped = cv2.warpPerspective(cand, Hm, (W, H), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    valid = cv2.warpPerspective(np.full(g2.shape, 255, np.uint8), Hm, (W, H)) > 0
    align["coverage"] = round(float(valid.mean()), 2)
    # photometric normalisation then diff
    a = cv2.GaussianBlur(g1, (5, 5), 0).astype(np.float32)
    b = cv2.GaussianBlur(cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.float32)
    b = (b - b[valid].mean()) / (b[valid].std() + 1e-6) * a[valid].std() + a[valid].mean()
    diff = np.abs(a - b)
    diff[~valid] = 0
    mask = (diff > sensitivity).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.dilate(mask, np.ones((9, 9), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = H * W * 0.0002
    boxes = [cv2.boundingRect(c) for c in cnts if cv2.contourArea(c) > min_area]
    res["align"] = align
    res["regions"] = [{"x": x, "y": y, "w": w, "h": h} for x, y, w, h in boxes]
    res["changed_area_pct"] = round(float((mask > 0).mean() * 100), 2)
    if align["coverage"] < 0.8:
        res["verdict"] = "Comparison unreliable"
        res["reason"] = "The later copy only covers part of the original (cropped?)."
    elif boxes:
        res["verdict"] = "Potential change found"
        res["reason"] = f"{len(boxes)} region(s) differ visibly from the trusted original."
    else:
        res["verdict"] = "No differences detected by this method"
        res["reason"] = "Small edits below the sensitivity level could still be missed."
    vis = cv2.addWeighted(ref, 0.5, warped, 0.5, 0)
    for x, y, w, h in boxes:
        cv2.rectangle(vis, (x, y), (x + w, y + h), (0, 0, 255), 3)
    ok, png = cv2.imencode(".png", vis)
    return res, png.tobytes() if ok else None
