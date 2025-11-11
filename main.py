import os
import base64
import requests
import json
import time
import re
import csv
import random
import pickle
from collections import defaultdict, Counter
import fitz  # PyMuPDF
from PIL import Image
import io
from rich.progress import Progress, BarColumn, TextColumn, TimeRemainingColumn, SpinnerColumn

# 配置参数
SILICONFLOW_API_KEY = "你的api-key"
PDF_FOLDER = "D:\\Python_Project\\python_project\\test"
MODEL_NAME = "Qwen/Qwen2.5-VL-72B-Instruct"
API_URL = "https://api.siliconflow.cn/v1/chat/completions"
DPI = 200  # 图像分辨率
REQUEST_DELAY = 3.0  # 增加请求延迟到3秒
MAX_RETRIES = 5  # API请求最大重试次数
MIN_DELAY = 2.0  # 最小延迟时间
MAX_DELAY = 60.0  # 最大延迟时间
PROGRESS_FILE = "progress_state.pkl"  # 进度保存文件


def save_progress_state(state):
    """保存进度状态到文件"""
    with open(PROGRESS_FILE, 'wb') as f:
        pickle.dump(state, f)


def load_progress_state():
    """从文件加载进度状态"""
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, 'rb') as f:
                return pickle.load(f)
        except:
            return None
    return None


def pdf_page_to_image(pdf_path, page_num):
    """将PDF页面转换为Base64编码的图像"""
    doc = fitz.open(pdf_path)
    page = doc.load_page(page_num)

    # 渲染页面为图像
    pix = page.get_pixmap(matrix=fitz.Matrix(DPI / 72, DPI / 72))
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    # 转换为Base64
    buffered = io.BytesIO()
    img.save(buffered, format="JPEG", quality=85)
    img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
    doc.close()
    return img_str


def siliconflow_chat_completion(messages, model=MODEL_NAME):
    """调用SiliconFlow API - 带重试机制和速率限制处理"""
    headers = {
        "Authorization": f"Bearer {SILICONFLOW_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 500
    }

    for attempt in range(MAX_RETRIES):
        try:
            response = requests.post(API_URL, headers=headers, json=payload, timeout=90)

            # 检查响应状态
            if response.status_code == 200:
                data = response.json()
                return data['choices'][0]['message']['content'].strip(), None

            # 处理速率限制错误 (429)
            elif response.status_code == 429:
                # 尝试从响应头获取重试时间
                retry_after = response.headers.get('Retry-After')
                wait_time = float(retry_after) if retry_after else min(MAX_DELAY, MIN_DELAY * (2 ** attempt))

                # 随机抖动避免所有请求同时重试
                jitter = random.uniform(0.5, 1.5)
                wait_time *= jitter

                error_msg = f"API速率限制: 将在 {wait_time:.1f}秒后重试 (尝试 {attempt + 1}/{MAX_RETRIES})"
                time.sleep(wait_time)
                continue

            else:
                error_msg = f"API错误: {response.status_code} {response.reason}"
                if response.text:
                    try:
                        error_detail = response.json().get("error", {}).get("message", response.text)
                        error_msg += f" - {error_detail}"
                    except:
                        error_msg += f" - {response.text[:200]}"
                return "", error_msg

        except requests.exceptions.RequestException as e:
            wait_time = min(MAX_DELAY, MIN_DELAY * (2 ** attempt))
            error_msg = f"网络请求失败: {str(e)} - 将在 {wait_time:.1f}秒后重试"
            time.sleep(wait_time)
            continue
        except (KeyError, ValueError) as e:
            return "", f"响应解析错误: {str(e)}"

    return "", "达到最大重试次数后仍然失败"


def normalize_chemical_name(name):
    """
    简单标准化化学名称
    保留原始大小写，仅做基本清理
    """
    # 移除多余空格和标点
    name = re.sub(r'[^\w\s-]', '', name.strip())
    return name


def process_pdf_library():
    """处理整个PDF文献库 - 优化版"""
    # 尝试加载之前的进度
    progress_state = load_progress_state()
    if progress_state:
        print(f"检测到未完成的进度，将从断点继续处理...")
        passivator_docs = progress_state['passivator_docs']
        unique_passivators = progress_state['unique_passivators']
        processed_files = progress_state['processed_files']
        api_errors = progress_state['api_errors']
        start_file_idx = progress_state['file_idx'] + 1
    else:
        # passivator_docs: 记录每个钝化剂出现的文献
        passivator_docs = defaultdict(set)
        # 使用元组自动去重 (passivator, doc_id)
        unique_passivators = set()
        api_errors = []
        processed_files = set()
        start_file_idx = 0

    # 获取所有PDF文件
    pdf_files = []
    for f in os.listdir(PDF_FOLDER):
        if f.lower().endswith('.pdf'):
            pdf_path = os.path.join(PDF_FOLDER, f)
            try:
                with fitz.open(pdf_path) as doc:
                    page_count = len(doc)
                    pdf_files.append((f, page_count))
            except Exception as e:
                print(f"无法读取文件: {f} - {str(e)}")

    # 过滤已处理的文件
    pdf_files = [(f, p) for f, p in pdf_files if f not in processed_files]

    total_pages = sum(pages for _, pages in pdf_files)
    print(f"发现 {len(pdf_files)} 篇文献待处理，共 {total_pages} 页...")

    # 进度条设置 - 使用嵌套进度条
    progress_columns = [
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TextColumn("•"),
        TimeRemainingColumn()
    ]

    with Progress(*progress_columns) as progress:
        # 主任务：处理所有文献
        main_task = progress.add_task(
            "[cyan]处理文献...",
            total=len(pdf_files),
            visible=True
        )

        for file_idx, (filename, num_pages) in enumerate(pdf_files):
            if file_idx < start_file_idx:
                progress.update(main_task, advance=1)
                continue

            pdf_path = os.path.join(PDF_FOLDER, filename)
            doc_id = os.path.splitext(filename)[0]  # 使用文件名作为文档ID

            # 更新主进度条
            progress.update(
                main_task,
                advance=1,
                description=f"[cyan]处理文献 {file_idx + 1}/{len(pdf_files)}: {filename[:20]}{'...' if len(filename) > 20 else ''}"
            )

            # 为当前文献创建子进度条
            with progress:
                page_task = progress.add_task(
                    f"[green]处理 {filename}...",
                    total=num_pages,
                    visible=True
                )

                try:
                    for page_num in range(num_pages):
                        # 更新页面进度
                        progress.update(
                            page_task,
                            advance=1,
                            description=f"[green]{filename} 页面 {page_num + 1}/{num_pages}"
                        )

                        # 将页面转换为图像
                        img_base64 = pdf_page_to_image(pdf_path, page_num)

                        # 创建多模态消息 - 强调FAPbI3体系
                        messages = [
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": (
                                            "你是有机光伏材料领域的专业研究员。请从这张文献页面图像中识别并列出所有"
                                            "专门用于FAPbI3钙钛矿体系的钝化剂(passivator)化学名称。\n"
                                            "重要要求：\n"
                                            "1. 只返回针对FAPbI3体系的钝化剂化学名称\n"
                                            "2. 多个名称用英文分号分隔(;)\n"
                                            "3. 不要添加任何解释、分析或前缀文本\n"
                                            "4. 严格按照以下示例格式之一输出：\n"
                                            "   - 多个名称: `CsI; RbI; EAI`\n"
                                            "   - 单个名称: `CsI`\n"
                                            "   - 没有钝化剂: `无`\n"
                                            "5. 如果无法确定，返回`无`\n"
                                            "请严格遵守输出格式要求，这是最重要的！"
                                        )
                                    },
                                    {
                                        "type": "image_url",
                                        "image_url": {
                                            "url": f"data:image/jpeg;base64,{img_base64}"
                                        }
                                    }
                                ]
                            }
                        ]

                        # 查询API
                        response, error = siliconflow_chat_completion(messages)

                        # 处理API响应
                        if error:
                            api_errors.append(f"{filename} 第 {page_num + 1} 页: {error}")
                            progress.print(f"[red]{error}[/]")

                            # 如果是速率限制错误，保存进度并等待
                            if "速率限制" in error or "429" in error:
                                # 保存当前进度
                                progress_state = {
                                    'passivator_docs': passivator_docs,
                                    'unique_passivators': unique_passivators,
                                    'api_errors': api_errors,
                                    'processed_files': processed_files | {filename},
                                    'file_idx': file_idx
                                }
                                save_progress_state(progress_state)
                                progress.print(f"[yellow]遇到速率限制，已保存进度。请稍后再运行程序继续处理...[/]")
                                return

                        # 解析结果
                        elif response and response.lower() != "无":
                            # 分割多个钝化剂名称
                            page_passivators = [normalize_chemical_name(p.strip())
                                                for p in response.split(';')
                                                if p.strip() and p.strip().lower() != "无"]

                            # 添加到全局集合 (自动去重)
                            for p in page_passivators:
                                unique_passivators.add((p, doc_id))
                                passivator_docs[p].add(doc_id)

                            if page_passivators:
                                progress.print(f"  页面 {page_num + 1} 发现钝化剂: {', '.join(page_passivators)}")

                        # 添加请求间延迟
                        time.sleep(REQUEST_DELAY + random.uniform(0, 1.0))

                except Exception as e:
                    progress.print(f"[red]处理文献 {filename} 时出错: {str(e)}")
                    api_errors.append(f"{filename} 处理错误: {str(e)}")
                    continue
                finally:
                    # 确保移除子任务
                    progress.remove_task(page_task)
                    # 标记文件已处理
                    processed_files.add(filename)

                    # 每处理完一个文件保存一次进度
                    progress_state = {
                        'passivator_docs': passivator_docs,
                        'unique_passivators': unique_passivators,
                        'api_errors': api_errors,
                        'processed_files': processed_files,
                        'file_idx': file_idx
                    }
                    save_progress_state(progress_state)

    # 处理完成后删除进度文件
    if os.path.exists(PROGRESS_FILE):
        os.remove(PROGRESS_FILE)

    # 创建最终统计
    final_counts = Counter()
    for passivator, doc_id in unique_passivators:
        final_counts[passivator] += 1

    # 准备CSV输出
    csv_filename = f"FAPbI3_passivators_{time.strftime('%Y%m%d-%H%M%S')}.csv"
    with open(csv_filename, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["Passivator", "文献出现次数", "相关文献"])

        for passivator, count in final_counts.most_common():
            # 获取相关文献列表
            related_docs = passivator_docs.get(passivator, set())
            doc_list = "; ".join(related_docs)

            # 截断过长的文献列表
            if len(doc_list) > 200:
                doc_list = doc_list[:197] + "..."

            writer.writerow([passivator, count, doc_list])

    # 打印统计结果
    print("\n\n" + "=" * 60)
    print(f"FAPbI3钙钛矿体系钝化剂统计结果 (基于{len(processed_files)}篇文献)")
    print("=" * 60)
    print(f"{'钝化剂':<30} {'出现文献数':<12} {'文献占比':<10}")
    print("-" * 60)

    total_docs = len(processed_files)
    for passivator, count in final_counts.most_common():
        percentage = (count / total_docs) * 100 if total_docs > 0 else 0
        print(f"{passivator:<30} {count:<12} {percentage:.1f}%")

    # 显示API错误汇总
    if api_errors:
        print("\n[!] API错误汇总:")
        for i, error in enumerate(api_errors[:10]):
            print(f"  {i + 1}. {error}")
        if len(api_errors) > 10:
            print(f"  还有 {len(api_errors) - 10} 个错误未显示...")

    print("\n" + "=" * 60)
    print(f"详细结果已保存到: {csv_filename}")


if __name__ == "__main__":
    process_pdf_library()