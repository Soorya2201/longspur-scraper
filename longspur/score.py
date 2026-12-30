"""Resume-to-job match score (0-100).

score = 50% skill coverage  (skills the posting asks for that the resume has)
      + 30% text similarity (TF-IDF cosine between resume and posting)
      + 20% title affinity  (title matches one of profile.scoring.target_titles)
      + small bonuses for Master's-friendly, new-grad, Bay Area and explicit 0-YOE postings,
then capped for titles outside the field (profile.scoring.caps: finance, lab science, electrical ...).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Dict, Iterable, List, Set

# canonical skill -> regex. Extend freely; both the resume and every posting are scanned with this list.
SKILLS: Dict[str, str] = {
    "python": r"\bpython\b", "java": r"\bjava\b(?!script)", "c++": r"\bc\+\+|\bcpp\b",
    "c": r"(?-i:(?<![\w\-./&(])C(?![\w+#\-./&]))(?=\s*(?:,|/|\)|and\b|or\b|programming|language|code|\+\+|$))|(?-i:\bC/C\+\+)|\bC language\b",
    "c#": r"\bc#", "go": r"\bgolang\b|\bgo\b(?= (?:lang|programming|services|and|,|/))", "rust": r"\brust\b",
    "javascript": r"\bjavascript\b|\bjs\b", "typescript": r"\btypescript\b|\bts\b(?=[,/ ])", "scala": r"\bscala\b",
    "kotlin": r"\bkotlin\b", "swift": r"\bswift\b", "r": r"\br\b(?=[,/ ](?:and|or|python|sql))", "matlab": r"\bmatlab\b",
    "sql": r"\bsql\b", "bash": r"\bbash\b|\bshell script", "cuda": r"\bcuda\b", "triton": r"\btriton\b",
    "pytorch": r"\bpytorch\b|\btorch\b", "tensorflow": r"\btensorflow\b", "jax": r"\bjax\b", "keras": r"\bkeras\b",
    "scikit-learn": r"scikit|sklearn", "numpy": r"\bnumpy\b", "pandas": r"\bpandas\b", "spark": r"\bspark\b|pyspark",
    "hugging face": r"hugging ?face|\btransformers library", "langchain": r"\blangchain\b", "llamaindex": r"llama ?index",
    "vllm": r"\bvllm\b", "onnx": r"\bonnx\b", "tensorrt": r"tensorrt", "ray": r"\bray\b(?= (?:serve|train|tune|cluster|,|/))",
    "machine learning": r"machine learning|\bml\b", "deep learning": r"deep learning|neural network",
    "llm": r"\bllms?\b|large language model", "generative ai": r"generative ai|\bgenai\b|gen ai",
    "nlp": r"\bnlp\b|natural language", "computer vision": r"computer vision|\bcv\b(?= (?:models|systems|and))|image (?:recognition|segmentation)",
    "reinforcement learning": r"reinforcement learning|\brlhf\b|\brl\b(?= (?:algorithms|policies|training|and))",
    "transformers": r"\btransformers?\b(?! (?:station|electrical))", "rag": r"\brag\b|retrieval[- ]augmented",
    "fine-tuning": r"fine[- ]?tun", "mixture of experts": r"mixture[- ]of[- ]experts|\bmoe\b", "diffusion": r"\bdiffusion\b",
    "recommender systems": r"recommend(?:er|ation) (?:systems?|engines?)|personalization", "information retrieval": r"information retrieval|search ranking|\branking\b",
    "statistics": r"\bstatistic", "a/b testing": r"a/b test|experimentation", "time series": r"time[- ]series",
    "optimization": r"\boptimization\b", "distributed training": r"distributed training|data parallel|model parallel|fsdp|deepspeed|megatron",
    "inference optimization": r"inference optimi|quantization|distillation|kv[- ]cache|model serving",
    "mlops": r"\bmlops\b|ml infrastructure|ml platform|model deployment", "evaluation": r"\bevals?\b|evaluation framework|benchmark",
    "agents": r"\bagents?\b|agentic|tool[- ]use", "embeddings": r"\bembeddings?\b|vector (?:db|database|search)",
    "aws": r"\baws\b|amazon web services|\bec2\b|\bs3\b|sagemaker|lambda functions", "gcp": r"\bgcp\b|google cloud|vertex ai|bigquery",
    "azure": r"\bazure\b", "docker": r"\bdocker\b|container", "kubernetes": r"kubernetes|\bk8s\b", "terraform": r"terraform",
    "linux": r"\blinux\b|\bunix\b", "git": r"\bgit\b|github|gitlab", "ci/cd": r"\bci/cd\b|continuous integration|github actions|jenkins",
    "distributed systems": r"distributed systems?", "microservices": r"microservices?", "rest apis": r"\brest(?:ful)?\b|\bapis?\b",
    "grpc": r"\bgrpc\b", "graphql": r"graphql", "kafka": r"\bkafka\b", "airflow": r"\bairflow\b", "dbt": r"\bdbt\b",
    "data pipelines": r"data pipelines?|\betl\b|\belt\b", "databases": r"postgres|mysql|database|\bnosql\b|mongodb|dynamodb|cassandra",
    "redis": r"\bredis\b", "snowflake": r"\bsnowflake\b", "react": r"\breact\b", "node.js": r"node\.?js|\bnode\b",
    "next.js": r"next\.?js", "frontend": r"front[- ]?end", "backend": r"back[- ]?end", "full stack": r"full[- ]?stack",
    "ios": r"\bios\b", "android": r"\bandroid\b", "systems programming": r"systems programming|operating systems|\bkernel\b",
    "compilers": r"\bcompilers?\b|\bllvm\b|\bmlir\b", "gpu": r"\bgpus?\b", "embedded": r"\bembedded\b|firmware|\brtos\b",
    "robotics": r"robotic|\bros\b|\bros2\b", "slam": r"\bslam\b|localization and mapping", "perception": r"\bperception\b",
    "security": (
        r"\b(?:cybersecurity|infosec|cryptograph\w*|encryption|authentication|authorization|zero[- ]trust|appsec)\b|"
        r"\b(?:software|application|app|cloud|network|cyber|systems?|platform|infra\w*|product|endpoint|hardware|firmware|device|ml|ai|kernel|code)\s+security\b|"
        r"\bsecurity\s+(?:engineer\w*|architect\w*|protocols?|vulnerabilit\w*|controls?|risks?|audits?|testing|posture|harness|reviews?|patch\w*|hardening|operations|features?|mechanisms?|tooling|best practices|by design|into)\b|"
        r"\b(?:build|incorporate|implement|embed|integrate)\s+security\b|"
        r"\bsecurity\s*[,/]\s*(?:networking|distributed|systems|software|cloud|databases|privacy)\b|"
        r"\b(?:networking|distributed\s+systems?|software|cloud|databases|operating\s+systems?)\s*[,/]\s*security\b"
    ), "networking": r"\bnetworking\b|tcp/ip", "algorithms": r"algorithms|data structures",
    "object-oriented design": r"object[- ]oriented|\booo?d\b|design patterns", "system design": r"system design|scalab",
    "testing": r"unit test|integration test|\btdd\b|pytest", "fastapi": r"fastapi", "flask": r"\bflask\b", "django": r"\bdjango\b",
    "debugging": r"\bdebug(?:s|ged|ging|ger)?\b|troubleshoot|root[- ]cause",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in SKILLS.items()}
_TOKEN = re.compile(r"[a-z][a-z0-9+#.]{1,}")
STOP = set("""a an and are as at be by for from has have in is it its of on or that the to was were will with you your we our
our us this these those they their them can may must should would could who what when where which while into about
across within including such other than more most very well also not but if then so all any each per via etc team
work working role job company experience years year strong ability skills knowledge using use build building help""".split())


def extract_skills(text: str) -> Set[str]:
    return {k for k, rx in _COMPILED.items() if rx.search(text or "")}


def _tokens(text: str) -> List[str]:
    return [t.strip(".") for t in _TOKEN.findall((text or "").lower()) if t not in STOP and len(t) > 2]


class TitleCaps:
    """profile.scoring.caps: the highest score a title outside the field can get, however many skills it mentions."""

    def __init__(self, profile: dict):
        self.rules = [(int(c["max"]), re.compile(c["titles"], re.I), re.compile(c["unless"], re.I) if c.get("unless") else None)
                      for c in (profile.get("scoring") or {}).get("caps") or []]

    def limit(self, title: str) -> int:
        for cap, titles, unless in self.rules:
            if titles.search(title or "") and not (unless and unless.search(title or "")):
                return cap
        return 99


class Scorer:
    def __init__(self, resume_text: str, fallback_skills: Iterable[str], profile: dict, corpus: Iterable[str]):
        sc = profile.get("scoring", {})
        self.has_resume = bool(resume_text.strip())
        if self.has_resume:
            self.skills = extract_skills(resume_text)
            base_text = resume_text
        else:
            self.skills = {s.lower() for s in fallback_skills}
            base_text = " ".join(fallback_skills) + " " + " ".join(sc.get("target_titles", []))
        self.caps = TitleCaps(profile)
        self.targets = [t.lower() for t in sc.get("target_titles", [])]
        docs = [_tokens(t) for t in corpus] + [_tokens(base_text)]
        df = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
        self.base_vec = self._vec(_tokens(base_text))

    def _vec(self, toks: List[str]) -> Dict[str, float]:
        tf = Counter(toks)
        v = {t: (1 + math.log(c)) * self.idf.get(t, 1.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def _cos(self, text: str) -> float:
        v = self._vec(_tokens(text))
        a, b = (v, self.base_vec) if len(v) < len(self.base_vec) else (self.base_vec, v)
        return sum(x * b.get(t, 0.0) for t, x in a.items())

    def score(self, title: str, description: str, bucket: str, loc_tier: str, yoe_min) -> dict:
        text = f"{title}\n{description}"
        job_skills = extract_skills(text)
        matched = sorted(job_skills & self.skills)
        missing = sorted(job_skills - self.skills)
        coverage = len(matched) / max(4, len(job_skills)) if job_skills else 0.3
        cos = min(1.0, self._cos(text) / 0.30) if description else 0.25
        tl = title.lower()
        affinity = 1.0 if any(t in tl for t in self.targets) else 0.4
        raw = 100 * (0.5 * coverage + 0.3 * cos + 0.2 * affinity)
        bonus = {"masters": 8, "grad": 5, "no_yoe": 0}.get(bucket, 0)
        bonus += 4 if loc_tier == "bay" else 0
        bonus += 3 if yoe_min == 0 else 0
        total = max(0, min(self.caps.limit(title), round(raw + bonus)))
        return {"score": total, "matched_skills": matched[:12], "missing_skills": missing[:8]}
