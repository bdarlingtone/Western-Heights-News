"""News taxonomy: categories, keyword weights and ranking criteria.

The keyword tables are deliberately data-driven so editors can extend the
taxonomy from the dashboard without touching code.
"""
from __future__ import annotations

# slug -> display metadata. `keywords` are weighted terms used by the
# classifier; the first entry of `strong` carries the greatest weight.
CATEGORIES: list[dict] = [
    {
        "slug": "ai",
        "name": "Artificial Intelligence",
        "emoji": "🤖",
        "description": "AI models, agents, research breakthroughs, regulation and ethics.",
        "weight": 1.25,
        "keywords": [
            "artificial intelligence", "generative ai", "genai", "openai", "chatgpt",
            "gpt-4", "gpt-5", "anthropic", "claude", "gemini", "deepmind", "machine learning",
            "deep learning", "neural network", "large language model", "llm", "ai agent",
            "ai agents", "ai model", "copilot", "hugging face", "mistral", "llama",
            "ai regulation", "ai safety", "ai governance", "robotics", "autonomous system",
            "prompt", "open-source model", "foundation model", "inference", "ai chip",
            "ai startup", "ai ethics", "image generation", "diffusion model",
        ],
    },
    {
        "slug": "cybersecurity",
        "name": "Cybersecurity",
        "emoji": "🛡️",
        "description": "Threats, breaches, ransomware, vulnerabilities, patches and privacy.",
        "weight": 1.35,
        "keywords": [
            "cybersecurity", "cyber attack", "cyberattack", "ransomware", "malware",
            "data breach", "breach", "vulnerability", "zero-day", "zero day", "exploit",
            "hacker", "hacking", "phishing", "botnet", "ddos", "spyware", "trojan",
            "security patch", "cve-", "credential", "encryption", "penetration testing",
            "security flaw", "cisa", "lockbit", "infostealer", "supply chain attack",
            "privacy", "surveillance", "identity theft", "fraud", "extortion",
        ],
    },
    {
        "slug": "networking",
        "name": "Networking & Telecoms",
        "emoji": "📡",
        "description": "5G/6G, satellite internet, fibre, network infrastructure and governance.",
        "weight": 1.1,
        "keywords": [
            "5g", "6g", "telecom", "telecommunications", "network", "router", "switch",
            "satellite internet", "starlink", "fibre", "fiber", "broadband", "spectrum",
            "ipv6", "wi-fi", "wifi", "cisco", "juniper", "subsea cable", "undersea cable",
            "mobile network", "gsma", "itu", "roaming", "sim card", "esim", "tower",
            "internet governance", "connectivity", "backbone", "latency", "carrier",
        ],
    },
    {
        "slug": "software",
        "name": "Software & Development",
        "emoji": "💻",
        "description": "Programming languages, frameworks, APIs, databases, DevOps and developer tooling.",
        "weight": 1.05,
        "keywords": [
            "developer", "programming", "python", "javascript", "typescript", "rust",
            "golang", "java", "php", "kotlin", "framework", "react", "next.js", "django",
            "node.js", "api", "sdk", "database", "postgresql", "mysql", "sqlite", "mongodb",
            "devops", "github", "gitlab", "open source", "open-source", "kubernetes",
            "docker", "compiler", "ide", "vs code", "npm", "package", "release", "changelog",
            "software engineering", "coding", "no-code", "low-code", "web development",
        ],
    },
    {
        "slug": "hardware",
        "name": "Hardware & Computing",
        "emoji": "⚙️",
        "description": "Processors, GPUs, data-centre silicon, quantum computing, devices and storage.",
        "weight": 1.05,
        "keywords": [
            "processor", "cpu", "gpu", "nvidia", "amd", "intel", "arm", "tsmc",
            "semiconductor", "chip", "chipset", "quantum computing", "qubit", "data center",
            "data centre", "server", "storage", "ssd", "smartphone", "iphone", "android",
            "pixel", "samsung", "laptop", "tablet", "wearable", "computer architecture",
            "ryzen", "snapdragon", "wafer", "lithography", "memory", "hbm",
        ],
    },
    {
        "slug": "cloud",
        "name": "Cloud & Infrastructure",
        "emoji": "☁️",
        "description": "AWS, Azure, Google Cloud, virtualisation, containers and enterprise infrastructure.",
        "weight": 1.1,
        "keywords": [
            "cloud computing", "aws", "amazon web services", "azure", "google cloud",
            "cloud security", "cloudflare", "virtualisation", "virtualization",
            "containerisation", "container", "kubernetes", "docker", "terraform",
            "serverless", "edge computing", "data centre", "infrastructure", "iaas", "paas",
            "s3", "ec2", "cloud migration", "hybrid cloud", "multi-cloud", "oracle cloud",
            "server administration", "sre", "uptime", "outage",
        ],
    },
    {
        "slug": "emerging",
        "name": "Emerging Technology",
        "emoji": "🚀",
        "description": "IoT, blockchain, AR/VR, autonomous vehicles, drones, space and digital transformation.",
        "weight": 1.0,
        "keywords": [
            "internet of things", "iot", "blockchain", "web3", "crypto", "bitcoin",
            "ethereum", "nft", "augmented reality", "virtual reality", "mixed reality",
            "ar glasses", "vr headset", "metaverse", "autonomous vehicle", "self-driving",
            "robotaxi", "drone", "satellite", "spacex", "rocket", "digital transformation",
            "smart city", "smart grid", "digital twin", "quantum internet", "biotech",
        ],
    },
    {
        "slug": "business",
        "name": "Tech Business & Industry",
        "emoji": "📈",
        "description": "Company announcements, acquisitions, funding, products and the global IT market.",
        "weight": 0.95,
        "keywords": [
            "acquisition", "acquires", "merger", "funding round", "raises", "valuation",
            "ipo", "earnings", "revenue", "startup", "investment", "partnership",
            "launch", "unveils", "announces", "pricing", "subscription", "layoffs",
            "antitrust", "regulator", "lawsuit", "microsoft", "apple", "google", "meta",
            "amazon", "nvidia", "salesforce", "layoff", "quarterly results", "market share",
        ],
    },
    {
        "slug": "africa",
        "name": "African Technology",
        "emoji": "🌍",
        "description": "Malawi ICT, Southern Africa, Kenya, Nigeria, South Africa, telecoms and digital policy.",
        "weight": 1.5,
        "keywords": [
            "malawi", "lilongwe", "blantyre", "zambia", "zimbabwe", "tanzania", "mozambique",
            "south africa", "kenya", "nigeria", "ghana", "rwanda", "ethiopia", "uganda",
            "africa", "african", "ecowas", "sadc", "comesa", "macra", "tnm", "airtel",
            "mtn", "safaricom", "vodacom", "econet", "liquid intelligent", "nexus",
            "fintech africa", "african startup", "digital skills", "ict policy",
        ],
    },
]

CATEGORY_BY_SLUG = {c["slug"]: c for c in CATEGORIES}

# Terms that indicate a high-impact / urgent story.
CRITICAL_TERMS = [
    "critical vulnerability", "actively exploited", "zero-day", "zero day",
    "emergency patch", "mass breach", "millions exposed", "widespread outage",
    "global outage", "critical flaw", "ransomware attack", "data breach affects",
    "urgent warning", "cisa warns", "exploited in the wild", "supply chain attack",
]

HIGH_IMPACT_TERMS = [
    "breakthrough", "unveils", "launches", "announces", "acquires", "raises",
    "record", "first-ever", "first ever", "groundbreaking", "major", "landmark",
    "new model", "open-sources", "open sources", "acquisition", "partnership",
    "regulation", "ban", "lawsuit", "billion", "million users",
]

LOW_SIGNAL_TERMS = [
    "deal of the day", "best deals", "how to watch", "horoscope", "puzzle",
    "wordle", "quiz", "giveaway", "coupon", "discount code", "review roundup",
]

# Reputable "wire-level" sources used for independent cross-checking.
CROSS_CHECK_SOURCES = [
    "reuters", "associated press", "ap news", "bbc", "financial times",
    "bloomberg", "the guardian", "cisa.gov", "microsoft", "google", "openai",
    "anthropic", "nvidia", "techcrunch", "the verge", "arstechnica", "arstechnica",
    "wired", "zdnet", "cnbc", "cyberscoop", "bleepingcomputer", "securityweek",
]

OPINION_MARKERS = ["opinion", "analysis", "editorial", "commentary", "column", "review"]

REGION_LABELS = ["Global", "Africa"]

PRIORITY_RULES = {
    "CRITICAL": "Major cybersecurity threat, actively exploited vulnerability or global outage",
    "HIGH": "Industry-shaping announcement, AI breakthrough or major innovation",
    "MEDIUM": "Relevant product update, research or industry development",
    "LOW": "General technology news with limited immediate impact",
}
