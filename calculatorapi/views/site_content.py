"""
GET /site-content: the admin-editable pages and the FAQ, in one response,
plus Henry's latest video for the home page.

Public and read-only. The frontend build fetches it once to bake the words
into the prerendered HTML, and a loaded page fetches it once after hydration
to pick up anything edited since the last build. Tens of kilobytes, a handful
of rows, so the pages and the FAQ are served straight from the database with
no cache. Writes are admin-only and happen through the Django admin, never here.

ONE FIELD IS NOT FROM THE DATABASE: `latest_video` ({video_id, title,
published_at} or null) is the newest long-form upload on Henry's channel,
read from YouTube's public feed and cached for 15 minutes
(calculatorapi/youtube_feed.py). It rides this route because the home page
already reads it: the build bakes the then-latest video into the HTML, and
the fetch after hydration swaps in a newer one only if he posted since.
Null when no fetch has ever worked; the home page then plays its fixed video.

`changelog_date` is the newest changelog entry's date ("2026-12-29", null with no
entries), for the home page's Changelog tile. The page used to download the whole
changelog, 36 KB and growing, to read that one date.
"""

from rest_framework import permissions, serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import youtube_feed
from calculatorapi.models import ChangelogEntry, FaqCategory, FaqItem, SitePage


class SitePageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SitePage
        fields = ("slug", "title", "meta_description", "body", "updated_at")


class FaqItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = FaqItem
        fields = ("slug", "question", "answer", "show_on_homepage")


class FaqCategorySerializer(serializers.ModelSerializer):
    # Items arrive ordered by FaqItem.Meta.ordering through the prefetch below.
    items = FaqItemSerializer(many=True, read_only=True)

    class Meta:
        model = FaqCategory
        fields = ("slug", "title", "items")


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def site_content(request):
    pages = SitePage.objects.all()
    categories = FaqCategory.objects.prefetch_related("items")
    return Response({
        "pages": SitePageSerializer(pages, many=True).data,
        "faq": FaqCategorySerializer(categories, many=True).data,
        "latest_video": youtube_feed.latest(),
        # The same "newest" as GET /changelog's first entry.
        "changelog_date": ChangelogEntry.objects.order_by("-date", "-id").values_list("date", flat=True).first(),
    })
