"""
SEO routes for Mindus Forge.
Public sitemap and robots.txt, served dynamically by Flask.
Only canonical, public marketing pages are included in the sitemap.
"""
from flask import Response
from xml.etree.ElementTree import Element, SubElement, tostring

CANONICAL_BASE_URL = "https://forge.indpns.com"

# Keep this list limited to routes that are genuinely public and intended
# to appear in search engines. Do not add login, dashboard, account or API URLs.
PUBLIC_SITEMAP_PATHS = (
    "/",
    "/about",
    "/demo",
    "/pricing",
    "/generation-levels",
    "/contact",
    "/explore",
    "/extensions/vscode",
    "/mcp",
    "/privacy",
    "/notice",
    "/terme",
)


def _absolute_url(path):
    return CANONICAL_BASE_URL.rstrip("/") + (path if path.startswith("/") else "/" + path)


def register_seo_routes(app):
    """Register /sitemap.xml and /robots.txt on the existing Flask app."""

    @app.get("/sitemap.xml", endpoint="mindus_forge_sitemap")
    def mindus_forge_sitemap():
        namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
        urlset = Element("urlset", xmlns=namespace)

        for path in PUBLIC_SITEMAP_PATHS:
            entry = SubElement(urlset, "url")
            SubElement(entry, "loc").text = _absolute_url(path)

        xml_bytes = tostring(urlset, encoding="utf-8", xml_declaration=True)
        response = Response(xml_bytes, mimetype="application/xml")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.get("/robots.txt", endpoint="mindus_forge_robots")
    def mindus_forge_robots():
        content = """User-agent: *
Allow: /
Disallow: /dashboard
Disallow: /profile
Disallow: /messages
Disallow: /my-jobs
Disallow: /my-applications
Disallow: /job-applicants
Disallow: /admin
Disallow: /api/
Disallow: /auth/
Disallow: /connect
Disallow: /credits
Disallow: /api-keys
Disallow: /token-documentation
Disallow: /vip
Disallow: /parametre
Disallow: /mindus_forge
Disallow: /all_project

Sitemap: https://forge.indpns.com/sitemap.xml
"""
        response = Response(content, mimetype="text/plain")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response
