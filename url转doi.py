import re
import pandas as pd


def extract_doi_from_url(url):
    """从URL中提取标准DOI号码"""
    # 处理特殊情况：Wiley Online Library的特定格式
    if 'onlinelibrary.wiley.com' in url:
        match = re.search(r'doi/([^?#]+)', url)
        if match:
            return match.group(1).strip('/')

    # 标准DOI.org模式
    if 'doi.org' in url:
        return url.split('doi.org/')[-1].split('?')[0].split('#')[0]

    # 通用匹配模式：寻找以10.开头的DOI格式
    doi_pattern = re.compile(r'10\.\d+/[^\s?#]+')
    match = doi_pattern.search(url)
    if match:
        return match.group(0)

    # 对特殊出版商的处理规则
    publishers = {
        'nature.com': re.compile(r'articles/([^\s?#]+)'),
        'science.org': re.compile(r'doi/([^\s?#]+)'),
        'acs.org': re.compile(r'doi/(?:abs|full)/([^\s?#]+)'),
        'sciencedirect.com': re.compile(r'article/pii/(\w+)')
    }

    for domain, pattern in publishers.items():
        if domain in url:
            match = pattern.search(url)
            if match:
                return match.group(1)

    # 无法解析的URL返回None
    return None


# 读取Excel文件
file_path = '钝化剂0620更新.xlsx'
df = pd.read_excel(file_path, sheet_name='Sheet1')

# 提取并转换DOI
doi_list = []
for url in df['DOI']:
    if pd.isna(url) or not url.strip():
        continue

    doi = extract_doi_from_url(url)
    doi_list.append(doi if doi else url)

# 保存到txt文件
output_file = 'doi_output.txt'
with open(output_file, 'w', encoding='utf-8') as f:
    for item in doi_list:
        f.write(item + '\n')

print(f"成功处理并保存了 {len(doi_list)} 个DOI到 {output_file}")