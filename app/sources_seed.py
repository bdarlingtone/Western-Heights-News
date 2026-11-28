"""Curated, editorially vetted RSS/Atom feeds.

Every feed URL is a public syndication endpoint published by the outlet.
Credibility (0-100) reflects editorial reputation and is used by the
ranking engine. Sources can be disabled or extended from the dashboard.
"""
from __future__ import annotations

BUILTIN_SOURCES: list[dict] = [
    # --- International technology -----------------------------------------
    {"name": "TechCrunch", "feed_url": "https://techcrunch.com/feed/", "website_url": "https://techcrunch.com/", "category": "business", "region": "Global", "credibility": 88},
    {"name": "The Verge", "feed_url": "https://www.theverge.com/rss/index.xml", "website_url": "https://www.theverge.com/", "category": "business", "region": "Global", "credibility": 88},
    {"name": "Ars Technica", "feed_url": "https://feeds.arstechnica.com/arstechnica/index", "website_url": "https://arstechnica.com/", "category": "hardware", "region": "Global", "credibility": 92},
    {"name": "Wired", "feed_url": "https://www.wired.com/feed/rss", "website_url": "https://www.wired.com/", "category": "emerging", "region": "Global", "credibility": 88},
    {"name": "ZDNET", "feed_url": "https://www.zdnet.com/news/rss.xml", "website_url": "https://www.zdnet.com/", "category": "business", "region": "Global", "credibility": 85},
    {"name": "CNET", "feed_url": "https://www.cnet.com/rss/news/", "website_url": "https://www.cnet.com/", "category": "hardware", "region": "Global", "credibility": 82},
    {"name": "Engadget", "feed_url": "https://www.engadget.com/rss.xml", "website_url": "https://www.engadget.com/", "category": "hardware", "region": "Global", "credibility": 83},
    {"name": "The Register", "feed_url": "https://www.theregister.com/headlines.atom", "website_url": "https://www.theregister.com/", "category": "cloud", "region": "Global", "credibility": 84},
    {"name": "MIT Technology Review", "feed_url": "https://www.technologyreview.com/feed/", "website_url": "https://www.technologyreview.com/", "category": "ai", "region": "Global", "credibility": 93},
    {"name": "VentureBeat", "feed_url": "https://venturebeat.com/feed/", "website_url": "https://venturebeat.com/", "category": "ai", "region": "Global", "credibility": 80},

    # --- AI & research -----------------------------------------------------
    {"name": "OpenAI News", "feed_url": "https://openai.com/news/rss.xml", "website_url": "https://openai.com/news/", "category": "ai", "region": "Global", "credibility": 96},
    {"name": "Google DeepMind Blog", "feed_url": "https://deepmind.google/blog/rss.xml", "website_url": "https://deepmind.google/discover/blog/", "category": "ai", "region": "Global", "credibility": 95},
    {"name": "Google AI Blog", "feed_url": "https://blog.google/technology/ai/rss/", "website_url": "https://blog.google/technology/ai/", "category": "ai", "region": "Global", "credibility": 94},
    {"name": "Anthropic News", "feed_url": "https://www.anthropic.com/news/feed.xml", "website_url": "https://www.anthropic.com/news", "category": "ai", "region": "Global", "credibility": 95},
    {"name": "Hugging Face Blog", "feed_url": "https://huggingface.co/blog/feed.xml", "website_url": "https://huggingface.co/blog", "category": "ai", "region": "Global", "credibility": 90},
    {"name": "Microsoft Research", "feed_url": "https://www.microsoft.com/en-us/research/feed/", "website_url": "https://www.microsoft.com/en-us/research/", "category": "ai", "region": "Global", "credibility": 92},
    {"name": "arXiv cs.AI", "feed_url": "http://export.arxiv.org/rss/cs.AI", "website_url": "https://arxiv.org/list/cs.AI/recent", "category": "ai", "region": "Global", "credibility": 86},

    # --- Cybersecurity -----------------------------------------------------
    {"name": "BleepingComputer", "feed_url": "https://www.bleepingcomputer.com/feed/", "website_url": "https://www.bleepingcomputer.com/", "category": "cybersecurity", "region": "Global", "credibility": 87},
    {"name": "Krebs on Security", "feed_url": "https://krebsonsecurity.com/feed/", "website_url": "https://krebsonsecurity.com/", "category": "cybersecurity", "region": "Global", "credibility": 93},
    {"name": "SecurityWeek", "feed_url": "https://www.securityweek.com/feed/", "website_url": "https://www.securityweek.com/", "category": "cybersecurity", "region": "Global", "credibility": 86},
    {"name": "CISA News", "feed_url": "https://www.cisa.gov/news.xml", "website_url": "https://www.cisa.gov/news-events", "category": "cybersecurity", "region": "Global", "credibility": 97},
    {"name": "The Hacker News", "feed_url": "https://feeds.feedburner.com/TheHackersNews", "website_url": "https://thehackernews.com/", "category": "cybersecurity", "region": "Global", "credibility": 84},
    {"name": "CyberScoop", "feed_url": "https://cyberscoop.com/feed/", "website_url": "https://cyberscoop.com/", "category": "cybersecurity", "region": "Global", "credibility": 85},

    # --- Developer & infrastructure ---------------------------------------
    {"name": "GitHub Blog", "feed_url": "https://github.blog/feed/", "website_url": "https://github.blog/", "category": "software", "region": "Global", "credibility": 93},
    {"name": "Stack Overflow Blog", "feed_url": "https://stackoverflow.blog/feed/", "website_url": "https://stackoverflow.blog/", "category": "software", "region": "Global", "credibility": 88},
    {"name": "AWS News Blog", "feed_url": "https://aws.amazon.com/blogs/aws/feed/", "website_url": "https://aws.amazon.com/blogs/", "category": "cloud", "region": "Global", "credibility": 92},
    {"name": "Google Cloud Blog", "feed_url": "https://cloudblog.withgoogle.com/rss/", "website_url": "https://cloud.google.com/blog/", "category": "cloud", "region": "Global", "credibility": 92},
    {"name": "Microsoft Azure Blog", "feed_url": "https://azure.microsoft.com/en-us/blog/feed/", "website_url": "https://azure.microsoft.com/en-us/blog/", "category": "cloud", "region": "Global", "credibility": 92},
    {"name": "Kubernetes Blog", "feed_url": "https://kubernetes.io/feed.xml", "website_url": "https://kubernetes.io/blog/", "category": "cloud", "region": "Global", "credibility": 91},
    {"name": "InfoQ", "feed_url": "https://feed.infoq.com/", "website_url": "https://www.infoq.com/", "category": "software", "region": "Global", "credibility": 83},

    # --- Networking & telecoms --------------------------------------------
    {"name": "Light Reading", "feed_url": "https://www.lightreading.com/rss.xml", "website_url": "https://www.lightreading.com/", "category": "networking", "region": "Global", "credibility": 82},
    {"name": "Telecoms.com", "feed_url": "https://www.telecoms.com/feed", "website_url": "https://www.telecoms.com/", "category": "networking", "region": "Global", "credibility": 78},
    {"name": "RCR Wireless", "feed_url": "https://www.rcrwireless.com/feed", "website_url": "https://www.rcrwireless.com/", "category": "networking", "region": "Global", "credibility": 78},

    # --- Hardware / semiconductors ----------------------------------------
    {"name": "Tom's Hardware", "feed_url": "https://www.tomshardware.com/feeds/all", "website_url": "https://www.tomshardware.com/", "category": "hardware", "region": "Global", "credibility": 80},
    {"name": "AnandTech", "feed_url": "https://www.anandtech.com/rss/", "website_url": "https://www.anandtech.com/", "category": "hardware", "region": "Global", "credibility": 85},
    {"name": "Semiconductor Engineering", "feed_url": "https://semiengineering.com/feed/", "website_url": "https://semiengineering.com/", "category": "hardware", "region": "Global", "credibility": 80},

    # --- African technology -----------------------------------------------
    {"name": "TechCabal", "feed_url": "https://techcabal.com/feed/", "website_url": "https://techcabal.com/", "category": "africa", "region": "Africa", "credibility": 85},
    {"name": "Disrupt Africa", "feed_url": "https://disrupt-africa.com/feed/", "website_url": "https://disruptafrica.com/", "category": "africa", "region": "Africa", "credibility": 80},
    {"name": "CIO Africa", "feed_url": "https://cioafrica.co/feed/", "website_url": "https://cioafrica.co/", "category": "africa", "region": "Africa", "credibility": 79},
    {"name": "ITWeb Africa", "feed_url": "https://itweb.africa/rss/news", "website_url": "https://itweb.africa/", "category": "africa", "region": "Africa", "credibility": 81},
    {"name": "Techpoint Africa", "feed_url": "https://techpoint.africa/feed/", "website_url": "https://techpoint.africa/", "category": "africa", "region": "Africa", "credibility": 80},
    {"name": "TechMoran", "feed_url": "https://techmoran.com/feed/", "website_url": "https://techmoran.com/", "category": "africa", "region": "Africa", "credibility": 70},
    {"name": "Ventureburn", "feed_url": "https://ventureburn.com/feed/", "website_url": "https://ventureburn.com/", "category": "africa", "region": "Africa", "credibility": 74},
    {"name": "Gizmodo Africa", "feed_url": "https://gizmodo.com/feed", "website_url": "https://gizmodo.com/", "category": "emerging", "region": "Global", "credibility": 76},

    # --- Southern & East African country desks -----------------------------
    # The brief names Malawi, Zambia, Zimbabwe, Tanzania, Mozambique, South
    # Africa and Kenya explicitly, so each gets dedicated national feeds where
    # the outlet publishes one. `country` drives the per-country coverage view.
    {"name": "Nyasa Times — Malawi", "feed_url": "https://www.nyasatimes.com/feed/", "website_url": "https://www.nyasatimes.com/", "category": "africa", "region": "Africa", "country": "Malawi", "credibility": 68},
    {"name": "Malawi Nation", "feed_url": "https://mwnation.com/feed/", "website_url": "https://mwnation.com/", "category": "africa", "region": "Africa", "country": "Malawi", "credibility": 71},
    {"name": "Zambia Monitor", "feed_url": "https://zambiamonitor.com/feed/", "website_url": "https://zambiamonitor.com/", "category": "africa", "region": "Africa", "country": "Zambia", "credibility": 64},
    {"name": "Lusaka Times — Technology", "feed_url": "https://www.lusakatimes.com/feed/", "website_url": "https://www.lusakatimes.com/", "category": "africa", "region": "Africa", "country": "Zambia", "credibility": 66},
    {"name": "Techzim — Zimbabwe", "feed_url": "https://www.techzim.co.zw/feed/", "website_url": "https://www.techzim.co.zw/", "category": "africa", "region": "Africa", "country": "Zimbabwe", "credibility": 76},
    {"name": "The Herald — Zimbabwe Business", "feed_url": "https://www.herald.co.zw/feed/", "website_url": "https://www.herald.co.zw/", "category": "africa", "region": "Africa", "country": "Zimbabwe", "credibility": 67},
    {"name": "Tanzania Tech", "feed_url": "https://tanzaniatech.com/feed/", "website_url": "https://tanzaniatech.com/", "category": "africa", "region": "Africa", "country": "Tanzania", "credibility": 62},
    {"name": "The Citizen — Tanzania", "feed_url": "https://www.thecitizen.co.tz/feed/", "website_url": "https://www.thecitizen.co.tz/", "category": "africa", "region": "Africa", "country": "Tanzania", "credibility": 72},
    {"name": "Notícias — Mozambique", "feed_url": "https://www.jornalnoticias.co.mz/feed/", "website_url": "https://www.jornalnoticias.co.mz/", "category": "africa", "region": "Africa", "country": "Mozambique", "credibility": 68},
    {"name": "MyBroadband — South Africa", "feed_url": "https://mybroadband.co.za/news/feed", "website_url": "https://mybroadband.co.za/", "category": "africa", "region": "Africa", "country": "South Africa", "credibility": 80},
    {"name": "ITWeb — South Africa", "feed_url": "https://www.itweb.co.za/rss/news", "website_url": "https://www.itweb.co.za/", "category": "africa", "region": "Africa", "country": "South Africa", "credibility": 82},
    {"name": "Nairobi Wire — Technology", "feed_url": "https://nairobiwire.com/feed/", "website_url": "https://nairobiwire.com/", "category": "africa", "region": "Africa", "country": "Kenya", "credibility": 70},
]

# Additional vetted feeds discovered during source research. Each is a public
# syndication endpoint; credibility ratings follow the same editorial rubric.
DISCOVERED_SOURCES: list[dict] = [
    # AI / research
    {"name": "Google Research Blog", "feed_url": "https://research.google/blog/rss/", "website_url": "https://research.google/blog/", "category": "ai", "region": "Global", "credibility": 92},
    {"name": "Meta AI Blog", "feed_url": "https://ai.meta.com/blog/rss/", "website_url": "https://ai.meta.com/blog/", "category": "ai", "region": "Global", "credibility": 90},
    {"name": "NVIDIA Blog", "feed_url": "https://blogs.nvidia.com/feed/", "website_url": "https://blogs.nvidia.com/", "category": "ai", "region": "Global", "credibility": 88},
    {"name": "MIT News — AI", "feed_url": "https://news.mit.edu/rss/topic/artificial-intelligence2", "website_url": "https://news.mit.edu/topic/artificial-intelligence2", "category": "ai", "region": "Global", "credibility": 93},
    {"name": "Stanford HAI", "feed_url": "https://hai.stanford.edu/news/rss.xml", "website_url": "https://hai.stanford.edu/news", "category": "ai", "region": "Global", "credibility": 92},
    {"name": "arXiv cs.LG", "feed_url": "http://export.arxiv.org/rss/cs.LG", "website_url": "https://arxiv.org/list/cs.LG/recent", "category": "ai", "region": "Global", "credibility": 84},
    # Cybersecurity
    {"name": "CISA Alerts", "feed_url": "https://www.cisa.gov/cybersecurity-advisories/all.xml", "website_url": "https://www.cisa.gov/news-events/cybersecurity-advisories", "category": "cybersecurity", "region": "Global", "credibility": 97},
    {"name": "Microsoft Security Blog", "feed_url": "https://www.microsoft.com/en-us/security/blog/feed/", "website_url": "https://www.microsoft.com/en-us/security/blog/", "category": "cybersecurity", "region": "Global", "credibility": 91},
    {"name": "Google Threat Analysis", "feed_url": "https://cloudblog.withgoogle.com/topics/threat-intelligence/rss/", "website_url": "https://cloud.google.com/blog/topics/threat-intelligence", "category": "cybersecurity", "region": "Global", "credibility": 90},
    {"name": "The Record", "feed_url": "https://therecord.media/feed", "website_url": "https://therecord.media/", "category": "cybersecurity", "region": "Global", "credibility": 87},
    {"name": "Schneier on Security", "feed_url": "https://www.schneier.com/feed/atom/", "website_url": "https://www.schneier.com/", "category": "cybersecurity", "region": "Global", "credibility": 90},
    # Developer / infrastructure
    {"name": "Microsoft DevBlogs", "feed_url": "https://devblogs.microsoft.com/feed/", "website_url": "https://devblogs.microsoft.com/", "category": "software", "region": "Global", "credibility": 89},
    {"name": "Docker Blog", "feed_url": "https://www.docker.com/blog/feed/", "website_url": "https://www.docker.com/blog/", "category": "cloud", "region": "Global", "credibility": 85},
    {"name": "Hacker News (Front Page)", "feed_url": "https://hnrss.org/frontpage", "website_url": "https://news.ycombinator.com/", "category": "software", "region": "Global", "credibility": 72},
    {"name": "Cloudflare Blog", "feed_url": "https://blog.cloudflare.com/rss/", "website_url": "https://blog.cloudflare.com/", "category": "cloud", "region": "Global", "credibility": 91},
    {"name": "CNCF Blog", "feed_url": "https://www.cncf.io/feed/", "website_url": "https://www.cncf.io/blog/", "category": "cloud", "region": "Global", "credibility": 87},
    # Networking / telecoms
    {"name": "RIPE Labs", "feed_url": "https://labs.ripe.net/feed", "website_url": "https://labs.ripe.net/", "category": "networking", "region": "Global", "credibility": 88},
    {"name": "APNIC Blog", "feed_url": "https://blog.apnic.net/feed/", "website_url": "https://blog.apnic.net/", "category": "networking", "region": "Global", "credibility": 87},
    {"name": "Capacity Media", "feed_url": "https://www.capacitymedia.com/rss", "website_url": "https://www.capacitymedia.com/", "category": "networking", "region": "Global", "credibility": 78},
    # Hardware
    {"name": "IEEE Spectrum", "feed_url": "https://spectrum.ieee.org/feeds/feed.rss", "website_url": "https://spectrum.ieee.org/", "category": "hardware", "region": "Global", "credibility": 92},
    {"name": "ServeTheHome", "feed_url": "https://www.servethehome.com/feed/", "website_url": "https://www.servethehome.com/", "category": "hardware", "region": "Global", "credibility": 80},
    {"name": "Phoronix", "feed_url": "https://www.phoronix.com/rss.php", "website_url": "https://www.phoronix.com/", "category": "hardware", "region": "Global", "credibility": 79},
    # Emerging technology
    {"name": "IEEE Spectrum — Robotics", "feed_url": "https://spectrum.ieee.org/feeds/topic/robotics.rss", "website_url": "https://spectrum.ieee.org/robotics", "category": "emerging", "region": "Global", "credibility": 90},
    {"name": "SpaceNews", "feed_url": "https://spacenews.com/feed/", "website_url": "https://spacenews.com/", "category": "emerging", "region": "Global", "credibility": 84},
    {"name": "CoinDesk", "feed_url": "https://www.coindesk.com/arc/outboundfeeds/rss/", "website_url": "https://www.coindesk.com/", "category": "emerging", "region": "Global", "credibility": 74},
    # Business
    {"name": "Reuters Technology", "feed_url": "https://www.reutersagency.com/feed/?best-topics=tech&post_type=best", "website_url": "https://www.reuters.com/technology/", "category": "business", "region": "Global", "credibility": 95},
    {"name": "CNBC Technology", "feed_url": "https://www.cnbc.com/id/19854910/device/rss/rss.html", "website_url": "https://www.cnbc.com/technology/", "category": "business", "region": "Global", "credibility": 87},
    {"name": "Rest of World", "feed_url": "https://restofworld.org/feed/latest/", "website_url": "https://restofworld.org/", "category": "business", "region": "Global", "credibility": 85},
    # Africa
    {"name": "Africa Tech Festival", "feed_url": "https://www.africatechfestival.com/news/rss.xml", "website_url": "https://www.africatechfestival.com/", "category": "africa", "region": "Africa", "credibility": 72},
    {"name": "The Africa Report — Tech", "feed_url": "https://www.theafricareport.com/category/technology/feed/", "website_url": "https://www.theafricareport.com/category/technology/", "category": "africa", "region": "Africa", "credibility": 79},
    {"name": "Kenya Tech News", "feed_url": "https://www.kenyatechnews.co.ke/feed/", "website_url": "https://www.kenyatechnews.co.ke/", "category": "africa", "region": "Africa", "country": "Kenya", "credibility": 68},
    {"name": "Gadgets Africa", "feed_url": "https://gadgets-africa.com/feed/", "website_url": "https://gadgets-africa.com/", "category": "africa", "region": "Africa", "credibility": 70},
    {"name": "Daily Trust — Tech (Nigeria)", "feed_url": "https://dailytrust.com/category/technology/feed/", "website_url": "https://dailytrust.com/category/technology/", "category": "africa", "region": "Africa", "credibility": 72},
]

# Convenience aliases for operators adding a source by bare domain.
FEED_ALIASES: dict[str, str] = {
    "techcrunch.com": "https://techcrunch.com/feed/",
    "theverge.com": "https://www.theverge.com/rss/index.xml",
    "arstechnica.com": "https://feeds.arstechnica.com/arstechnica/index",
    "wired.com": "https://www.wired.com/feed/rss",
    "zdnet.com": "https://www.zdnet.com/news/rss.xml",
    "cnet.com": "https://www.cnet.com/rss/news/",
    "engadget.com": "https://www.engadget.com/rss.xml",
    "github.blog": "https://github.blog/feed/",
    "stackoverflow.blog": "https://stackoverflow.blog/feed/",
    "techcabal.com": "https://techcabal.com/feed/",
    "disrupt-africa.com": "https://disrupt-africa.com/feed/",
    "itweb.africa": "https://itweb.africa/rss/news",
}


def resolve_feed_input(value: str) -> str:
    """Turn a bare domain into its known feed URL; leave URLs untouched."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        return raw
    key = raw.lower().removeprefix("www.")
    return FEED_ALIASES.get(key, f"https://{key}/feed/")


# Malawian / regional outlets. Many do not publish stable RSS feeds; these
# are kept as monitoring targets and can be enabled once a feed is confirmed.
MALAWI_MONITORS: list[dict] = [
    {"name": "Malawi Communications Regulatory Authority (MACRA)", "website_url": "https://www.macra.org.mw/", "category": "africa", "region": "Africa", "credibility": 90},
    {"name": "Malawi Government — ICT & Digital Economy", "website_url": "https://www.malawi.gov.mw/", "category": "africa", "region": "Africa", "credibility": 88},
    {"name": "Nyasa Times — Technology", "website_url": "https://www.nyasatimes.com/", "category": "africa", "region": "Africa", "credibility": 70},
    {"name": "The Nation (Malawi) — Business", "website_url": "https://mwnation.com/", "category": "africa", "region": "Africa", "credibility": 74},
    {"name": "Times of Zambia — Technology", "website_url": "https://times.co.zm/", "category": "africa", "region": "Africa", "credibility": 70},
    {"name": "The Herald (Zimbabwe) — Tech", "website_url": "https://www.herald.co.zw/", "category": "africa", "region": "Africa", "credibility": 68},
    {"name": "Daily News Tanzania", "website_url": "https://dailynews.co.tz/", "category": "africa", "region": "Africa", "credibility": 68},
    {"name": "Notícias (Mozambique)", "website_url": "https://www.jornalnoticias.co.mz/", "category": "africa", "region": "Africa", "credibility": 68},
]
