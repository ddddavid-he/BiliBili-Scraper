"""Cookie 处理模块"""
import json
from pathlib import Path
from .config import YT_DLP_COOKIE_FILE, COOKIE_JSON_FILE


def save_cookies_to_netscape_format(cookies):
    """将 Playwright cookies 转换为 Netscape 格式并保存到文件供 yt-dlp 使用。"""
    with open(YT_DLP_COOKIE_FILE, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n")
        for cookie in cookies:
            # yt-dlp 不处理过期时间为 -1 的 session cookies
            if cookie.get("expires", -1) == -1:
                continue
            domain = cookie.get("domain", "")
            include_subdomains = "TRUE" if domain.startswith('.') else "FALSE"
            path = cookie.get("path", "/")
            secure = "TRUE" if cookie.get("secure") else "FALSE"
            expires = str(int(cookie.get("expires", 0)))
            name = cookie.get("name", "")
            value = cookie.get("value", "")
            f.write(f"{domain}\t{include_subdomains}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")


async def save_cookies_after_login(page):
    """在登录后保存 cookies（Netscape 格式和 JSON 格式）。"""
    cookies = await page.context.cookies()
    save_cookies_to_netscape_format(cookies)
    # 保存为 JSON 供后续恢复
    with open(COOKIE_JSON_FILE, "w") as f:
        json.dump(await page.context.storage_state(), f)
