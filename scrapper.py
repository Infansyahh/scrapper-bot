import asyncio
import os
import sqlite3
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

BASE_URL = "https://putusan3.mahkamahagung.go.id"
DOWNLOAD_DIR = "downloads_pdf_2026"
DB_NAME = "scrapper_progres_db"


def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS downloaded_files (
            pdf_url TEXT PRIMARY KEY,
            filename TEXT,
            status TEXT,
            downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def is_already_downloaded(pdf_url):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM downloaded_files WHERE pdf_url = ?", (pdf_url,)
    )
    result = cursor.fetchone()
    conn.close()
    return result is not None


def mark_as_downloaded(pdf_url, filename):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT OR IGNORE INTO downloaded_files (pdf_url, filename, status)
        VALUES (?, ?, 'SUCCESS')
        """,
        (pdf_url, filename),
    )
    conn.commit()
    conn.close()


async def download_pdf_with_retry(page, pdf_url, retries=3):
    for attempt in range(1, retries + 1):
        try:
            res = await page.evaluate("""async (url) => {
                try {
                    const response = await fetch(url);
                    if (!response.ok) return { success: false, status: response.status };
                    const buf = await response.arrayBuffer();
                    return { success: true, data: Array.from(new Uint8Array(buf)) };
                } catch (e) {
                    return { success: false, error: e.toString() };
                }
            }""", pdf_url)

            if res and res.get("success"):
                return bytes(res["data"])

            await asyncio.sleep(2)
        except Exception:
            await asyncio.sleep(2)

    return None


async def main():
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    init_db()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 720},
        )
        page = await context.new_page()

        print("Membuka browser dan melewati proteksi WAF...")
        await page.goto(BASE_URL, wait_until="networkidle")
        await page.wait_for_timeout(3000)

        # Loop otomatis terus-menerus sampai tidak ada file yang gagal diunduh
        pass_round = 1
        while True:
            print(f"\n==========================================")
            print(f"   MEMULAI PASS UNDUHAN KE-{pass_round}")
            print(f"==========================================")

            total_failed_in_pass = 0

            for page_num in range(1, 11):
                page_url = f"{BASE_URL}/direktori/index/tahunjenis/putus/tahun/2026/page/{page_num}.html"
                print(f"\n--- Memproses Indeks Halaman {page_num} ---")

                try:
                    response = await page.goto(page_url, wait_until="domcontentloaded")
                    if response.status != 200:
                        print(f"[STATUS {response.status}] Gagal membuka halaman indeks {page_num}")
                        total_failed_in_pass += 1
                        continue
                except Exception as e:
                    print(f"[ERROR INDEX] {e}")
                    total_failed_in_pass += 1
                    continue

                html = await page.content()
                soup = BeautifulSoup(html, "html.parser")

                detail_links = []
                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"]
                    if "/direktori/putusan/" in href:
                        detail_links.append(urljoin(BASE_URL, href))

                for detail_url in detail_links:
                    file_id = detail_url.split("/")[-1].replace(".html", "") + ".pdf"

                    # Skip file yang sudah sukses diunduh sebelumnya
                    if is_already_downloaded(detail_url):
                        continue

                    try:
                        await page.goto(detail_url, wait_until="domcontentloaded")
                        await page.wait_for_timeout(1000)

                        detail_html = await page.content()
                        detail_soup = BeautifulSoup(detail_html, "html.parser")

                        pdf_url = None
                        for a_tag in detail_soup.find_all("a", href=True):
                            href = a_tag["href"]
                            if href.endswith(".pdf") or "/pdf/" in href:
                                pdf_url = urljoin(BASE_URL, href)
                                break

                        if pdf_url:
                            filepath = os.path.join(DOWNLOAD_DIR, file_id)
                            pdf_bytes = await download_pdf_with_retry(page, pdf_url)

                            if pdf_bytes:
                                with open(filepath, "wb") as f:
                                    f.write(pdf_bytes)
                                mark_as_downloaded(detail_url, file_id)
                                print(f"[OK] Berhasil Mengunduh: {file_id}")
                            else:
                                print(f"[GAGAL] Akan dicoba lagi pada pass berikutnya: {file_id}")
                                total_failed_in_pass += 1

                    except Exception as e:
                        print(f"[ERROR] Kendala pada {detail_url}: {e}")
                        total_failed_in_pass += 1

            if total_failed_in_pass == 0:
                print("\n🎉 SEMUA FILE PDF BERHASIL DIUNDUH 100%! PROGRAM SELESAI. 🎉")
                break
            else:
                print(f"\n[INFO] Ada {total_failed_in_pass} file/halaman yang belum selesai. Menunggu 5 detik sebelum melangsungkan Pass Ke-{pass_round + 1}...")
                pass_round += 1
                await asyncio.sleep(5)

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())