"""登录处理模块"""
import os
from PIL import Image
from pyzbar import pyzbar
import qrcode
from .config import QR_CODE_PATH
from .cookies import save_cookies_after_login
from .logger import get_logger

logger = get_logger(__name__)


async def check_and_handle_login(page, current_url: str):
    """检查登录模态框并处理二维码登录过程。"""
    try:
        login_modal = await page.wait_for_selector(".bili-mini-mask", timeout=5000)
        logger.info("登录必需。请扫描下方二维码。")

        qr_code_element = await login_modal.query_selector(".login-scan-box")
        if not qr_code_element:
            logger.warning("未找到二维码元素。")
            return False

        # 获取二维码截图并显示在终端
        await qr_code_element.screenshot(path=str(QR_CODE_PATH))
        img = Image.open(QR_CODE_PATH)
        qr_data = pyzbar.decode(img)[0].data.decode("utf-8")
        
        qr_obj = qrcode.QRCode()
        qr_obj.border = 1
        qr_obj.add_data(qr_data)
        qr_obj.make()
        qr_obj.print_ascii()
        
        # 等待用户扫描二维码
        logger.info("等待登录... (30秒超时)")
        try:
            await page.wait_for_selector(".bili-mini-mask", state="hidden", timeout=30000)
            logger.info("登录成功！")
            os.remove(QR_CODE_PATH)
            
            # 登录成功后保存 cookies
            await save_cookies_after_login(page)
            
            # 重新加载原始页面以继续任务
            logger.info(f"重新加载原始页面: {current_url}")
            await page.goto(current_url, wait_until="networkidle", timeout=60000)
            return True
        except Exception:
            logger.error("登录超时。退出。")
            return False

    except Exception:
        # 如果未找到登录模态框，假设已登录
        return True
