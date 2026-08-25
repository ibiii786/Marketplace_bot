import os
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set
import pandas as pd

DEFAULT_DB_PATH = os.path.join("data", "marketplace.db")


def get_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """
    Returns an active SQLite database connection with row factory configured.
    Ensures the parent directory exists before connecting.
    """
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """
    Initializes the SQLite database schema and creates necessary indexes.
    Safe to execute multiple times (idempotent).
    """
    schema_sql = """
    CREATE TABLE IF NOT EXISTS listings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        keyword TEXT NOT NULL,
        location TEXT NOT NULL,
        title TEXT NOT NULL,
        price REAL NOT NULL,
        description TEXT,
        emoji_count INTEGER DEFAULT 0,
        scraped_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        listing_id INTEGER,
        file_path TEXT NOT NULL,
        image_hash TEXT NOT NULL,
        is_high_quality BOOLEAN NOT NULL,
        FOREIGN KEY(listing_id) REFERENCES listings(id)
    );

    CREATE INDEX IF NOT EXISTS idx_listings_keyword ON listings(keyword);
    CREATE INDEX IF NOT EXISTS idx_listings_location ON listings(location);
    CREATE INDEX IF NOT EXISTS idx_images_hash ON images(image_hash);
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.executescript(schema_sql)
        conn.commit()


def insert_listing(
    keyword: str,
    location: str,
    title: str,
    price: float,
    description: str = "",
    emoji_count: int = 0,
    scraped_at: Optional[str] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> int:
    """
    Inserts a single scraped listing into the listings table.
    Returns the auto-generated primary key ID of the inserted record.
    """
    if scraped_at is None:
        scraped_at = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    insert_sql = """
    INSERT INTO listings (keyword, location, title, price, description, emoji_count, scraped_at)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            insert_sql,
            (keyword, location, title, price, description, emoji_count, scraped_at),
        )
        conn.commit()
        return cursor.lastrowid


def insert_image(
    listing_id: Optional[int],
    file_path: str,
    image_hash: str,
    is_high_quality: bool,
    db_path: str = DEFAULT_DB_PATH,
) -> int:
    """
    Inserts a processed image metadata record into the images table.
    Returns the auto-generated primary key ID.
    """
    insert_sql = """
    INSERT INTO images (listing_id, file_path, image_hash, is_high_quality)
    VALUES (?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            insert_sql,
            (listing_id, file_path, image_hash, 1 if is_high_quality else 0),
        )
        conn.commit()
        return cursor.lastrowid


def get_existing_hashes(db_path: str = DEFAULT_DB_PATH) -> List[str]:
    """
    Retrieves all unique perceptual image hashes stored in the database.
    Used for Hamming distance duplicate checks during image processing.
    """
    query = "SELECT DISTINCT image_hash FROM images WHERE image_hash IS NOT NULL AND image_hash != ''"
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        rows = cursor.fetchall()
        return [row["image_hash"] for row in rows]


def get_all_listings(db_path: str = DEFAULT_DB_PATH) -> pd.DataFrame:
    """
    Loads all listings from the database as a pandas DataFrame.
    """
    with get_connection(db_path) as conn:
        query = "SELECT * FROM listings ORDER BY scraped_at DESC"
        df = pd.read_sql_query(query, conn)
        return df


def get_metrics_summary(db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    """
    Computes aggregate metrics for the dashboard header:
    - Total Scraped Listings
    - Unique Images Stored
    - Low-Quality Assets Filtered
    - Average Market Price
    """
    summary = {
        "total_listings": 0,
        "unique_images": 0,
        "low_quality_assets": 0,
        "avg_price": 0.0,
    }
    with get_connection(db_path) as conn:
        cursor = conn.cursor()

        # Listings count and average price
        cursor.execute("SELECT COUNT(*), AVG(price) FROM listings")
        row = cursor.fetchone()
        if row:
            summary["total_listings"] = row[0] or 0
            summary["avg_price"] = round(row[1] or 0.0, 2)

        # Unique images count
        cursor.execute("SELECT COUNT(DISTINCT image_hash) FROM images")
        img_row = cursor.fetchone()
        if img_row:
            summary["unique_images"] = img_row[0] or 0

        # Low-quality assets count
        cursor.execute("SELECT COUNT(*) FROM images WHERE is_high_quality = 0")
        lq_row = cursor.fetchone()
        if lq_row:
            summary["low_quality_assets"] = lq_row[0] or 0

    return summary


def export_training_dataset(
    output_csv_path: str,
    days: int = 30,
    db_path: str = DEFAULT_DB_PATH,
) -> pd.DataFrame:
    """
    Selects all scraped organic records over a specified timeframe (e.g. last 30 days).
    Performs automated data cleaning:
      - Strips any currency symbols ($, CAD, USD, commas) and ensures price is FLOAT.
      - Fills missing description fields with 'NaN'.
      - Adds calculated metrics: title_length, emoji_count, rank_order.
    Exports the cleaned DataFrame to a flat CSV file ready for tabular model training.
    """
    cutoff_date = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    query = """
    SELECT id, keyword, location, title, price, description, emoji_count, scraped_at
    FROM listings
    WHERE scraped_at >= ?
    ORDER BY keyword, location, scraped_at ASC
    """

    with get_connection(db_path) as conn:
        df = pd.read_sql_query(query, conn, params=(cutoff_date,))

    if df.empty:
        # Fallback to query all listings if no records within window
        with get_connection(db_path) as conn:
            df = pd.read_sql_query("SELECT id, keyword, location, title, price, description, emoji_count, scraped_at FROM listings ORDER BY keyword, location, scraped_at ASC", conn)

    if not df.empty:
        # 1. Price cleaning and float casting
        def clean_price(val: Any) -> float:
            if pd.isna(val):
                return 0.0
            if isinstance(val, (int, float)):
                return float(val)
            s = str(val)
            s = re.sub(r"[^\d.]", "", s)
            try:
                return float(s)
            except ValueError:
                return 0.0

        df["price"] = df["price"].apply(clean_price)

        # 2. Fill missing description fields with "NaN" string
        df["description"] = df["description"].fillna("NaN")
        df["description"] = df["description"].apply(lambda x: "NaN" if str(x).strip() == "" else x)

        # 3. Add calculated metrics
        df["title_length"] = df["title"].fillna("").astype(str).str.len()
        df["emoji_count"] = df["emoji_count"].fillna(0).astype(int)
        df["rank_order"] = df.groupby(["keyword", "location"]).cumcount() + 1
    else:
        # Create empty DataFrame with required schema columns
        df = pd.DataFrame(
            columns=[
                "id",
                "keyword",
                "location",
                "title",
                "price",
                "description",
                "emoji_count",
                "scraped_at",
                "title_length",
                "rank_order",
            ]
        )

    # Ensure parent output directory exists
    os.makedirs(os.path.dirname(os.path.abspath(output_csv_path)), exist_ok=True)
    df.to_csv(output_csv_path, index=False, encoding="utf-8")
    return df
