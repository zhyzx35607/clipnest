"""生成用于演示真实中英文图片文字识别的聊天截图样例。"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "image-text-chat-error.png"
CHINESE_FONT = Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")
LATIN_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def font(size: int, *, latin: bool = False) -> ImageFont.FreeTypeFont:
    preferred = LATIN_FONT if latin else CHINESE_FONT
    fallback = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    selected = preferred if preferred.is_file() else fallback
    if not selected.is_file():
        raise SystemExit("缺少中英文字体，请安装文泉驿正黑或 Noto Sans CJK 字体。")
    return ImageFont.truetype(str(selected), size)


def main() -> None:
    image = Image.new("RGB", (1600, 1120), "#f2f5f8")
    draw = ImageDraw.Draw(image)

    draw.rectangle((0, 0, 1600, 112), fill="#24364b")
    draw.ellipse((48, 35, 90, 77), fill="#5dd6b0")
    draw.text((112, 26), "ClipNest · 运维讨论", font=font(34), fill="white")
    draw.text((112, 70), "Service Desk  /  2026-12-12 09:42", font=font(22, latin=True), fill="#d8e2ec")
    draw.rounded_rectangle((1260, 32, 1545, 82), radius=24, fill="#344d67")
    draw.text((1290, 43), "截图归档演示", font=font(22), fill="white")

    draw.rounded_rectangle((80, 150, 1520, 985), radius=28, fill="white", outline="#dce3ea", width=2)
    draw.text((120, 180), "周五 · 故障排查", font=font(27), fill="#52677c")
    draw.line((120, 230, 1480, 230), fill="#e7edf2", width=2)

    # 左侧消息卡片
    draw.rounded_rectangle((132, 272, 1030, 525), radius=22, fill="#edf3f8")
    draw.text((168, 294), "林晓  ·  09:44", font=font(21), fill="#60768b")
    draw.text((168, 339), "客户反馈：订单退款状态不同步，页面一直显示处理中。", font=font(30), fill="#1e2a35")
    draw.text((168, 393), "复现步骤：打开订单详情，再查看退款记录。", font=font(26), fill="#35485a")
    draw.text((168, 445), "请把“订单退款状态不同步”加入问题检索关键词。", font=font(25), fill="#35485a")

    # 右侧英文错误信息，提供明确可搜索的错误码和 trace id
    draw.rounded_rectangle((508, 555, 1468, 844), radius=22, fill="#e9f6f1")
    draw.text((548, 576), "Alex Chen  ·  09:46", font=font(21, latin=True), fill="#497363")
    draw.text((548, 625), "Payment service returned an error", font=font(29, latin=True), fill="#1e2a35")
    draw.rounded_rectangle((548, 681, 1428, 802), radius=12, fill="#17212b")
    draw.text((576, 699), "HTTP 502 Bad Gateway", font=font(27, latin=True), fill="#ffcc80")
    draw.text((576, 742), "error_code: ERR-CN-4821", font=font(25, latin=True), fill="#f3f6f8")
    draw.text((576, 777), "trace_id: CN-2026-4821", font=font(23, latin=True), fill="#c9d6e2")

    draw.rounded_rectangle((132, 867, 1468, 947), radius=17, fill="#fff4dc")
    draw.text((163, 887), "备注：修复上线后请再次确认退款状态，并保留这张中英双语截图。", font=font(25), fill="#75531a")

    draw.rectangle((0, 1040, 1600, 1120), fill="#e4eaf0")
    draw.text((60, 1063), "本地演示图片 · 可用 ClipNest 识别并搜索：订单退款状态不同步 / ERR-CN-4821", font=font(22), fill="#516274")
    image.save(OUTPUT, optimize=True)
    print(OUTPUT)


if __name__ == "__main__":
    main()
