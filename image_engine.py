import os
from io import BytesIO
from typing import Any, Dict, List, Optional, Set, Tuple
import cv2
import imagehash
import numpy as np
import requests
from PIL import Image

HIGH_RES_DIR = os.path.join("assets", "unique_high_res")
LOW_RES_DIR = os.path.join("assets", "low_quality")

# Ensure required assets directories exist
os.makedirs(HIGH_RES_DIR, exist_ok=True)
os.makedirs(LOW_RES_DIR, exist_ok=True)


def is_duplicate_hash(
    curr_hash: imagehash.ImageHash,
    existing_hashes: List[str],
    max_hamming_distance: int = 2,
) -> bool:
    """
    Compares current perceptual hash against a collection of existing hex hash strings.
    Returns True if Hamming distance < max_hamming_distance (duplicate detected).
    """
    for stored_hash_str in existing_hashes:
        if not stored_hash_str:
            continue
        try:
            stored_hash = imagehash.hex_to_hash(stored_hash_str)
            if (curr_hash - stored_hash) < max_hamming_distance:
                return True
        except Exception:
            continue
    return False


def process_and_store_image(
    image_url: Optional[str],
    existing_hashes: List[str],
    listing_id: Optional[int] = None,
) -> Tuple[Optional[str], Optional[str], bool]:
    """
    Downloads an image from URL into memory, computes perceptual hash for deduplication,
    evaluates resolution and blur variance via OpenCV, and routes to the appropriate directory.

    Returns:
        (saved_file_path, image_hash_str, is_high_quality)
        If image is duplicate or invalid, saved_file_path will be None.
    """
    if not image_url or not str(image_url).startswith("http"):
        return None, None, False

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        }
        response = requests.get(image_url, headers=headers, timeout=10)
        if response.status_code != 200 or not response.content:
            return None, None, False

        img_bytes = response.content
        pil_img = Image.open(BytesIO(img_bytes)).convert("RGB")

        # 1. Deduplication via Perceptual Hash
        curr_hash = imagehash.phash(pil_img)
        curr_hash_str = str(curr_hash)

        if is_duplicate_hash(curr_hash, existing_hashes, max_hamming_distance=2):
            return None, curr_hash_str, False

        # 2. Quality Evaluation
        width, height = pil_img.size

        # Convert PIL to OpenCV BGR and Grayscale for blur variance check
        cv_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
        blur_variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())

        # Quality criteria: Width >= 500, Height >= 500, Laplacian variance >= 100.0
        is_high_quality = bool(width >= 500 and height >= 500 and blur_variance >= 100.0)

        # 3. File System Routing and Storage
        target_dir = HIGH_RES_DIR if is_high_quality else LOW_RES_DIR
        file_prefix = f"listing_{listing_id}" if listing_id is not None else "listing"
        file_name = f"{file_prefix}_{curr_hash_str}.jpg"
        file_path = os.path.join(target_dir, file_name)

        pil_img.save(file_path, "JPEG", quality=90)
        return file_path, curr_hash_str, is_high_quality

    except Exception as e:
        print(f"Error processing image {image_url}: {e}")
        return None, None, False


def batch_process_listing_images(
    listings_with_ids: List[Dict[str, Any]],
    existing_hashes: List[str],
) -> List[Dict[str, Any]]:
    """
    Processes images for a batch of scraped listings.
    Updates the local existing_hashes pool dynamically to avoid duplicate saves in the same run.
    Returns list of processed image records ready for database insertion.
    """
    processed_records: List[Dict[str, Any]] = []
    known_hashes = list(existing_hashes)

    for item in listings_with_ids:
        listing_id = item.get("id")
        image_url = item.get("image_url")
        if not image_url:
            continue

        file_path, img_hash, is_hq = process_and_store_image(
            image_url=image_url,
            existing_hashes=known_hashes,
            listing_id=listing_id,
        )

        if img_hash:
            known_hashes.append(img_hash)

        if file_path and img_hash:
            processed_records.append(
                {
                    "listing_id": listing_id,
                    "file_path": file_path,
                    "image_hash": img_hash,
                    "is_high_quality": is_hq,
                }
            )

    return processed_records
