import os
import re
from datetime import datetime
from typing import List
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import database as db
import git_manager as gm
import image_engine as ie
import scraper

# Page Configuration
st.set_page_config(
    page_title="Marketplace Scraping & Analysis Dashboard",
    page_icon="🛒",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom Styling for modern typography & card aesthetics
st.markdown(
    """
    <style>
    .main-title {
        font-size: 2.2rem;
        font-weight: 700;
        color: #1E293B;
        margin-bottom: 0.2rem;
    }
    .sub-title {
        font-size: 1.0rem;
        color: #64748B;
        margin-bottom: 1.5rem;
    }
    .metric-card {
        background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 16px;
        text-align: center;
    }
    .metric-value {
        font-size: 1.8rem;
        font-weight: 700;
        color: #0F172A;
    }
    .metric-label {
        font-size: 0.85rem;
        color: #64748B;
        text-transform: uppercase;
        letter-spacing: 0.05em;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# Initialize database schema on app startup
db.init_db()


def load_dashboard_data():
    """Loads all listings and aggregate metrics."""
    df_listings = db.get_all_listings()
    metrics = db.get_metrics_summary()
    return df_listings, metrics


def main():
    # Sidebar Setup
    st.sidebar.title("🛒 Scraping Controls")
    st.sidebar.markdown("Configure target parameters and run local pipeline actions.")

    # Facebook Authentication Session Controls
    st.sidebar.subheader("👤 Facebook Authentication")
    is_connected = scraper.is_session_saved()
    if is_connected:
        st.sidebar.success("🟢 Facebook Account Connected")
        if st.sidebar.button("🔓 Clear Saved Session", use_container_width=True):
            scraper.clear_saved_session()
            st.sidebar.info("Session removed.")
            st.rerun()
    else:
        st.sidebar.warning("🟡 Unauthenticated (Guest Mode)")
        st.sidebar.caption("Log in once to access full Marketplace listings without IP blocks.")
        if st.sidebar.button("🔑 Login to Facebook (One-Time)", use_container_width=True):
            with st.spinner("Opening browser window... Please log in to your Facebook account."):
                login_res = scraper.interactive_facebook_login()
                if login_res["success"]:
                    st.sidebar.success(login_res["message"])
                    st.toast("Facebook authenticated successfully!", icon="✅")
                    st.rerun()
                else:
                    st.sidebar.error(login_res["message"])

    st.sidebar.markdown("---")
    st.sidebar.subheader("🎯 Search Targeting")

    # Target Keyword & City Selection
    selected_keyword_preset = st.sidebar.selectbox(
        "Target Keyword",
        options=["Custom..."] + scraper.DEFAULT_KEYWORDS,
        index=1,
    )
    if selected_keyword_preset == "Custom...":
        target_keyword = st.sidebar.text_input("Enter Custom Keyword", value="PlayStation 5")
    else:
        target_keyword = selected_keyword_preset

    selected_location_preset = st.sidebar.selectbox(
        "Target Location / City",
        options=["Custom..."] + scraper.DEFAULT_LOCATIONS,
        index=1,
    )
    if selected_location_preset == "Custom...":
        target_location = st.sidebar.text_input("Enter Custom City Slug", value="newyork")
    else:
        target_location = selected_location_preset

    headless_mode = st.sidebar.checkbox("Headless Browser", value=True)
    scroll_cycles = st.sidebar.slider("Scroll Depth (Lazy Load Cycles)", min_value=1, max_value=6, value=2)

    st.sidebar.markdown("---")
    st.sidebar.subheader("⚡ Pipeline Actions")

    # Action 1: Run and Stop Pipeline Controls
    col_start, col_stop = st.sidebar.columns([3, 2])
    start_pipeline = col_start.button("🚀 Start Scrape", use_container_width=True)
    stop_pipeline = col_stop.button("🛑 Stop", use_container_width=True)

    if stop_pipeline:
        scraper.request_stop()
        st.sidebar.warning("🛑 Stop signal requested.")

    if start_pipeline:
        if not target_keyword.strip():
            st.sidebar.error("Please provide a valid keyword.")
        else:
            with st.spinner(f"Scraping '{target_keyword}' in '{target_location}'..."):
                progress_bar = st.progress(0)
                status_text = st.empty()

                status_text.text("Launching Playwright browser session...")
                progress_bar.progress(20)

                try:
                    scraped_items = scraper.run_scrape_session(
                        keyword=target_keyword,
                        location=target_location,
                        headless=headless_mode,
                        scroll_cycles=scroll_cycles,
                    )
                    progress_bar.progress(50)

                    was_stopped = scraper.is_stop_requested()
                    if was_stopped:
                        status_text.text(f"Scrape halted early. Saving {len(scraped_items)} captured listings...")
                    else:
                        status_text.text(f"Scraped {len(scraped_items)} organic listings. Inserting to database...")

                    inserted_records = []
                    existing_hashes = db.get_existing_hashes()

                    for item in scraped_items:
                        listing_id = db.insert_listing(
                            keyword=item["keyword"],
                            location=item["location"],
                            title=item["title"],
                            price=item["price"],
                            description=item.get("description", ""),
                            emoji_count=item.get("emoji_count", 0),
                        )
                        item["id"] = listing_id
                        inserted_records.append(item)

                    progress_bar.progress(75)
                    status_text.text("Processing, hashing, and routing images...")

                    # Process images with deduplication and blur routing
                    processed_images = ie.batch_process_listing_images(
                        listings_with_ids=inserted_records,
                        existing_hashes=existing_hashes,
                    )

                    for img_rec in processed_images:
                        db.insert_image(
                            listing_id=img_rec["listing_id"],
                            file_path=img_rec["file_path"],
                            image_hash=img_rec["image_hash"],
                            is_high_quality=img_rec["is_high_quality"],
                        )

                    progress_bar.progress(100)
                    status_text.empty()
                    progress_bar.empty()

                    if was_stopped:
                        st.toast(
                            f"Scrape stopped early! Saved {len(inserted_records)} listings and {len(processed_images)} unique images.",
                            icon="⚠️",
                        )
                        st.warning(
                            f"🛑 Scrape stopped by user. Safely stored **{len(inserted_records)}** listings and **{len(processed_images)}** images."
                        )
                    else:
                        st.toast(
                            f"Pipeline complete! {len(inserted_records)} listings and {len(processed_images)} unique images stored.",
                            icon="✅",
                        )
                        st.success(
                            f"Successfully scraped **{len(inserted_records)}** listings and stored **{len(processed_images)}** unique images."
                        )
                except Exception as e:
                    st.sidebar.error(f"Pipeline execution error: {e}")
                    st.error(f"Scraping error: {e}")

    # Action 2: Export ML Dataset (.CSV)
    st.sidebar.markdown("---")
    st.sidebar.subheader("📦 Dataset & Export")
    export_days = st.sidebar.number_input("Timeframe Window (Days)", min_value=1, max_value=365, value=30)
    
    if st.sidebar.button("📥 Export ML Dataset (.CSV)", use_container_width=True):
        with st.spinner("Generating cleaned ML training dataset..."):
            export_path = os.path.join("data", f"ml_training_dataset_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.csv")
            df_exported = db.export_training_dataset(output_csv_path=export_path, days=int(export_days))
            if not df_exported.empty:
                st.sidebar.success(f"Exported {len(df_exported)} rows to `{export_path}`")
                csv_bytes = df_exported.to_csv(index=False).encode("utf-8")
                st.sidebar.download_button(
                    label="⬇️ Download CSV File",
                    data=csv_bytes,
                    file_name="marketplace_ml_dataset.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
            else:
                st.sidebar.warning("No listings found to export for the given timeframe.")

    # Action 3: Sync to GitHub
    st.sidebar.markdown("---")
    st.sidebar.subheader("🔄 Version Control")
    custom_commit_msg = st.sidebar.text_input("Commit Message (Optional)", "")
    if st.sidebar.button("🐙 Sync to GitHub", use_container_width=True):
        with st.spinner("Staging data/assets and syncing upstream..."):
            sync_result = gm.sync_repository(commit_message=custom_commit_msg)
            if sync_result["success"]:
                st.sidebar.success(sync_result["message"])
                st.toast("GitHub sync successful!", icon="🐙")
            else:
                st.sidebar.warning(sync_result["message"])
            with st.sidebar.expander("View Git Logs"):
                st.code(sync_result["details"])

    # Main Dashboard Header
    st.markdown('<div class="main-title">Marketplace Data Scraping & Analysis Dashboard</div>', unsafe_allow_html=True)
    st.markdown('<div class="sub-title">Automated local intelligence, perceptual image deduplication, and ML feature pipeline</div>', unsafe_allow_html=True)

    # Load and render metrics
    df_listings, metrics = load_dashboard_data()

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Total Scraped Listings</div>
                <div class="metric-value">{metrics['total_listings']:,}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col2:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Unique Images Stored</div>
                <div class="metric-value">{metrics['unique_images']:,}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col3:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Low-Quality Filtered</div>
                <div class="metric-value">{metrics['low_quality_assets']:,}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col4:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Average Market Price</div>
                <div class="metric-value">${metrics['avg_price']:,.2f}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # Tabs for Visualizations, Data Table, and Asset Inspector
    tab1, tab2, tab3 = st.tabs(["📊 Market Visualizations", "📋 Cleaned Listings Table", "🖼️ Image Asset Gallery"])

    with tab1:
        if df_listings.empty:
            st.info("No scraped listing data available yet. Run the pipeline from the sidebar to collect data.")
        else:
            # 1. Top Title Keywords Bar Chart
            st.subheader("1. Top Title Keywords Frequency & Average Price")
            stopwords = {
                "a", "an", "the", "and", "or", "in", "on", "at", "to", "for", "with",
                "of", "by", "from", "is", "new", "used", "like", "condition", "-", "&",
            }
            word_records = []
            for _, row in df_listings.iterrows():
                title = str(row.get("title", ""))
                price = float(row.get("price", 0.0))
                words = re.findall(r"\b[A-Za-z0-9]{2,}\b", title.lower())
                for w in set(words) - stopwords:
                    word_records.append({"word": w, "price": price})

            if word_records:
                df_words = pd.DataFrame(word_records)
                word_summary = (
                    df_words.groupby("word")
                    .agg(frequency=("price", "count"), avg_price=("price", "mean"))
                    .reset_index()
                    .sort_values(by="frequency", ascending=False)
                    .head(15)
                )

                fig_words = px.bar(
                    word_summary.sort_values(by="frequency", ascending=True),
                    x="frequency",
                    y="word",
                    orientation="h",
                    color="avg_price",
                    color_continuous_scale="Blues",
                    labels={"frequency": "Listing Count", "word": "Keyword in Title", "avg_price": "Avg Price ($)"},
                    title="Most Frequent Words in Organic Listings",
                )
                fig_words.update_layout(height=400, margin=dict(l=20, r=20, t=40, b=20))
                st.plotly_chart(fig_words, use_container_width=True)

            col_chart_a, col_chart_b = st.columns(2)

            with col_chart_a:
                # 2. Price Distribution vs Ranking / Sequence
                st.subheader("2. Price Distribution vs. Organic Sequence")
                df_scatter = df_listings.copy()
                df_scatter["sequence_id"] = range(1, len(df_scatter) + 1)
                
                fig_scatter = px.scatter(
                    df_scatter,
                    x="sequence_id",
                    y="price",
                    color="keyword",
                    hover_data=["title", "location", "emoji_count"],
                    labels={"sequence_id": "Listing Index / Rank Order", "price": "Price ($)"},
                    title="Price Points Across Organic Items",
                )
                fig_scatter.update_layout(height=380, margin=dict(l=20, r=20, t=40, b=20))
                st.plotly_chart(fig_scatter, use_container_width=True)

            with col_chart_b:
                # 3. Daily Volume Trends Line Chart
                st.subheader("3. Daily Scraping Volume Trends")
                df_trends = df_listings.copy()
                df_trends["date"] = pd.to_datetime(df_trends["scraped_at"]).dt.date
                daily_counts = df_trends.groupby("date").size().reset_index(name="count")

                fig_line = px.line(
                    daily_counts,
                    x="date",
                    y="count",
                    markers=True,
                    labels={"date": "Date", "count": "Listings Collected"},
                    title="Daily Scraping Volume",
                )
                fig_line.update_layout(height=380, margin=dict(l=20, r=20, t=40, b=20))
                st.plotly_chart(fig_line, use_container_width=True)

    with tab2:
        st.subheader("Explore Database Records")
        if df_listings.empty:
            st.info("Database is empty. Run a scrape session to view listings.")
        else:
            col_f1, col_f2 = st.columns(2)
            with col_f1:
                kw_filter = st.multiselect("Filter by Keyword", options=df_listings["keyword"].unique().tolist())
            with col_f2:
                loc_filter = st.multiselect("Filter by Location", options=df_listings["location"].unique().tolist())

            filtered_df = df_listings.copy()
            if kw_filter:
                filtered_df = filtered_df[filtered_df["keyword"].isin(kw_filter)]
            if loc_filter:
                filtered_df = filtered_df[filtered_df["location"].isin(loc_filter)]

            st.dataframe(
                filtered_df[
                    ["id", "keyword", "location", "title", "price", "emoji_count", "description", "scraped_at"]
                ],
                use_container_width=True,
                height=450,
            )

    with tab3:
        st.subheader("Local Image Asset Gallery")
        high_res_path = os.path.join("assets", "unique_high_res")
        low_res_path = os.path.join("assets", "low_quality")

        high_res_files = [
            os.path.join(high_res_path, f)
            for f in os.listdir(high_res_path)
            if f.lower().endswith((".jpg", ".jpeg", ".png"))
        ] if os.path.exists(high_res_path) else []

        low_res_files = [
            os.path.join(low_res_path, f)
            for f in os.listdir(low_res_path)
            if f.lower().endswith((".jpg", ".jpeg", ".png"))
        ] if os.path.exists(low_res_path) else []

        subtab_hq, subtab_lq = st.tabs([f"✨ High Quality ({len(high_res_files)})", f"⚠️ Low Quality / Blurry ({len(low_res_files)})"])

        with subtab_hq:
            if not high_res_files:
                st.info("No high-quality images stored yet.")
            else:
                cols = st.columns(4)
                for idx, img_p in enumerate(high_res_files[:24]):
                    with cols[idx % 4]:
                        st.image(img_p, caption=os.path.basename(img_p), use_container_width=True)

        with subtab_lq:
            if not low_res_files:
                st.info("No low-quality images stored.")
            else:
                cols = st.columns(4)
                for idx, img_p in enumerate(low_res_files[:24]):
                    with cols[idx % 4]:
                        st.image(img_p, caption=os.path.basename(img_p), use_container_width=True)


if __name__ == "__main__":
    main()
