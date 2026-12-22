from django.apps import AppConfig


class CalculatorapiConfig(AppConfig):
    name = 'calculatorapi'
    # Section heading shown in the Django admin (default would be "Calculatorapi").
    verbose_name = 'Uma Musume Data'

    def ready(self):
        # Connects the content-write signals that drop the cached
        # /calculator-data payload. Imported here rather than at module scope
        # because ready() is the first point at which the model registry is
        # populated. -> calculatorapi/public_payload_cache.py
        from calculatorapi import public_payload_cache  # pylint: disable=import-outside-toplevel
        public_payload_cache.connect_invalidation_signals()
        # The same for the team builder's catalogue, GET /pvp-catalogue.
        # -> calculatorapi/pvp_catalogue_cache.py
        from calculatorapi import pvp_catalogue_cache  # pylint: disable=import-outside-toplevel
        pvp_catalogue_cache.connect_invalidation_signals()
        # The same for GET /skills and the skill pages. -> calculatorapi/skills_cache.py
        from calculatorapi import skills_cache  # pylint: disable=import-outside-toplevel
        skills_cache.connect_invalidation_signals()
        # The same for one PvP guide's page, GET /pvp-guides/<kind>/<id>.
        # -> calculatorapi/pvp_guide_cache.py
        from calculatorapi import pvp_guide_cache  # pylint: disable=import-outside-toplevel
        pvp_guide_cache.connect_invalidation_signals()
        # The same for the course map's skill zones. -> calculatorapi/course_zones_cache.py
        from calculatorapi import course_zones_cache  # pylint: disable=import-outside-toplevel
        course_zones_cache.connect_invalidation_signals()
        # A deleted post or comment strips its moderation card in Discord.
        # -> calculatorapi/moderation_cards.py
        from calculatorapi import moderation_cards  # pylint: disable=import-outside-toplevel
        moderation_cards.connect_signals()
        # Hands the Partner ID client its settings, since it imports no Django.
        # Reads them and nothing more: the first lookup is what logs in, so a
        # command, a migration or a test never does. -> partner_lookup/__init__.py
        import partner_lookup  # pylint: disable=import-outside-toplevel
        from django.conf import settings  # pylint: disable=import-outside-toplevel
        partner_lookup.configure(
            enabled=settings.PARTNER_LOOKUP_ENABLED,
            refresh_token=settings.PARTNER_LOOKUP_STEAM_REFRESH_TOKEN,
            account=settings.PARTNER_LOOKUP_ACCOUNT,
        )
