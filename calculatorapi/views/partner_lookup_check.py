"""
A staff-only page for trying one Partner ID lookup on the real server, before
any page of the site uses them.

Like views/analytics.py, this carries no auth logic: it is wrapped with
``admin.site.admin_view()`` in calculatorproject/urls.py, which asks for a staff
login with its second factor.

It says found or not, and never sends the veteran: she is another player's.
"""

from django.http import JsonResponse

import partner_lookup


def partner_lookup_check(request):
    """
    ``?partner_id=123456789``  asks for that ID and says how it is getting on.

    Answers at once, so the first load says "waiting": reload until it changes.
    A reload shares the first lookup (partner_lookup.submit) unless that one
    came back unavailable, which is asked again. The reason is in
    `health.failures`. Without a partner_id, only the health.
    """
    body = {}
    status = 200
    partner_id = request.GET.get("partner_id")
    if partner_id is not None:
        try:
            body["status"] = partner_lookup.submit(partner_id).status
        except ValueError as error:
            body["error"], status = str(error), 400
        except partner_lookup.QueueFull:
            body["status"] = "full"
        except partner_lookup.Unavailable:
            body["status"] = "unavailable"
    body["health"] = partner_lookup.health()
    return JsonResponse(body, status=status)
