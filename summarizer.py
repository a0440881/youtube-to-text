import re
from typing import List, Dict, Any

def extract_summary(full_text: str, segments: List[Dict[str, Any]], title: str = "") -> Dict[str, Any]:
    """
    Extract high-quality key takeaways and structured summary from transcript segments.
    Runs locally and fast without external API keys.
    """
    if not segments:
        return {
            "overview": "無足夠文字內容進行摘要。",
            "key_points": [],
            "conclusion": ""
        }

    # Filter out empty or music segments
    valid_segments = []
    for s in segments:
        text = s.get("text", "").strip()
        if not text or text.startswith("[") and text.endswith("]"):
            continue
        valid_segments.append(s)

    if not valid_segments:
        valid_segments = segments

    total_count = len(valid_segments)
    
    # 1. Overview (first 2-3 meaningful sentences)
    overview_sentences = []
    for s in valid_segments[:min(5, total_count)]:
        t = s["text"].strip()
        if len(t) > 6 and t not in overview_sentences:
            overview_sentences.append(t)
        if len(overview_sentences) >= 2:
            break
    
    overview = "，".join(overview_sentences)
    if overview and not overview.endswith("。"):
        overview += "。"
    if not overview:
        overview = f"本影片主要探討關於「{title or '影片主題'}」之核心內容。"

    # 2. Key Points (select 3 to 5 evenly distributed informative sections)
    key_points = []
    num_points = min(5, max(3, total_count // 10))
    step = max(1, total_count // num_points)

    indices = [i * step for i in range(num_points)]
    # Ensure last part is included
    if indices[-1] < total_count - 1 and len(indices) < 5:
        indices.append(total_count - 1)

    used_texts = set()
    for idx in indices:
        if idx >= total_count:
            continue
        
        # Pick the most substantial sentence in this window (+- 2)
        window = valid_segments[max(0, idx - 1): min(total_count, idx + 3)]
        best_seg = max(window, key=lambda x: len(x.get("text", "")), default=valid_segments[idx])
        
        text = best_seg.get("text", "").strip()
        time_str = best_seg.get("time_str", "00:00")
        
        if text and text not in used_texts and len(text) > 4:
            used_texts.add(text)
            key_points.append({
                "time_str": time_str,
                "start": best_seg.get("start", 0),
                "point": text
            })

    # 3. Conclusion (last 1-2 meaningful sentences)
    conclusion_sentences = []
    for s in reversed(valid_segments[max(0, total_count - 6):]):
        t = s["text"].strip()
        if len(t) > 6 and t not in conclusion_sentences:
            conclusion_sentences.insert(0, t)
        if len(conclusion_sentences) >= 2:
            break

    conclusion = "，".join(conclusion_sentences)
    if conclusion and not conclusion.endswith("。"):
        conclusion += "。"
    if not conclusion:
        conclusion = "演講者在結尾進行了整體回顧與要點總結。"

    return {
        "title": title,
        "overview": overview,
        "key_points": key_points,
        "conclusion": conclusion
    }
