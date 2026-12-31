from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework import routers
from calculatorapi.views import (
    TeamTrialsRankViewSet,
    ClubRankViewSet,
    ChampionsMeetingRankViewSet,
    LeagueOfHeroesRankViewSet,
    LeagueOfHeroesViewSet,
    CalculatorViewSet,
    ChangelogEntryViewSet,
    PatreonSupporterViewSet,
    UmaViewSet,
)
from calculatorapi.admin_pvp import PictureAutocompleteJsonView
from calculatorapi.views.admin_images import admin_image_library
from calculatorapi.views.analytics import analytics_dashboard
from calculatorapi.views.partner_lookup_check import partner_lookup_check
from calculatorapi.views.user import user_logout
from calculatorapi.views.account import account_detail
from calculatorapi.views.site_admin import (
    site_admin_action,
    site_admin_attention,
    site_admin_attention_dismiss,
    site_admin_batch,
    site_admin_bot_preview,
    site_admin_timeline_events,
    site_admin_lab_as_of,
    site_admin_lab_dates,
    site_admin_lab_dry_run,
    site_admin_lab_publish,
    site_admin_lab_script,
    site_admin_lab_scripts,
    site_admin_lab_snapshot,
    site_admin_changes,
    site_admin_delete_preview,
    site_admin_images,
    site_admin_impact,
    site_admin_list,
    site_admin_new,
    site_admin_pick,
    site_admin_record,
    site_admin_revert,
    site_admin_revert_batch,
    site_admin_search,
    site_admin_game_gachas,
    site_admin_game_race,
    site_admin_schema,
)
from calculatorapi.views.plan_routes import plan_detail, plan_list
from calculatorapi.views.plan_public import public_plan_copy, public_plan_summary
from calculatorapi.views.account_linking import (
    account_link_complete,
    account_link_delete,
    account_link_start,
)
from calculatorapi.views.visits import site_visit
from calculatorapi.views.bot_api import (
    bot_blocked_term,
    bot_database,
    bot_digest,
    bot_health,
    bot_item,
    bot_message,
    bot_message_claim,
    bot_moderate,
    bot_queue,
    bot_queue_entry,
    bot_queue_move,
    bot_queue_sync,
    bot_reports,
    bot_unblock,
    bot_undo,
    bot_upcoming,
    bot_upkeep,
)
from calculatorapi.views.patreon_supporters import patreon_sync
from calculatorapi.views.game_data_versions import game_data_versions_view
from calculatorapi.views.gacha_pool import gacha_pool
from calculatorapi.views.game_gacha import game_gacha_list
from calculatorapi.views.site_content import site_content
from calculatorapi.views.pvp_guide import pvp_guide_detail
from calculatorapi.views.pvp_guide_editor import (
    pvp_guide_changelog_entry,
    pvp_guide_changelog_list,
    pvp_guide_copy_from,
    pvp_guide_create,
    pvp_guide_document_view,
    pvp_guide_editable,
    pvp_guide_editor_detail,
    pvp_guide_revision_detail,
    pvp_guide_revision_list,
    pvp_guide_track_greens,
)
from calculatorapi.views.pvp_catalogue import pvp_catalogue
from calculatorapi.views.race_course import race_course_shape, race_course_skill_zones
from calculatorapi.views.rankings import (
    rankings_gallery, rankings_guides, rankings_players, rankings_pull_plans, rankings_pvp, rankings_team_trials,
)
from calculatorapi.views.skills import skill_detail, skill_list
from calculatorapi.views.star_pieces import star_pieces
from calculatorapi.views.team_trials import (
    team_trials_affinity_view,
    team_trials_lineup_detail, team_trials_lineup_list, team_trials_match_detail, team_trials_match_list,
    team_trials_match_skills,
    team_trials_planned_runner_detail, team_trials_planned_runner_order,
    team_trials_rules_view, team_trials_sparks_view, team_trials_week_detail, team_trials_week_list,
)
from calculatorapi.views.encyclopedia import (
    encyclopedia_card, encyclopedia_card_effects, encyclopedia_index, encyclopedia_uma,
)
from calculatorapi.views.pvp_team import pvp_team_detail, pvp_team_list
from calculatorapi.views.pvp_run import (
    pvp_run_final, pvp_run_history, pvp_run_list, pvp_run_slots, pvp_run_ticket,
)
from calculatorapi.views.partner_lookup import partner_lookup_detail, partner_lookup_list
from calculatorapi.views.trained_uma import (
    trained_uma_detail, trained_uma_details, trained_uma_import, trained_uma_list, trained_uma_lookup,
    trained_uma_sparks,
)
from calculatorapi.views.pull_record import pull_record_detail, pull_record_import, pull_record_list
from calculatorapi.views.roster import roster_clear, roster_detail, roster_import
from calculatorapi.views.gallery import (
    gallery_comment_detail,
    gallery_comment_vote,
    guide_comments,
    gallery_my_posts,
    gallery_post_save,
    gallery_post_comments,
    gallery_post_copy,
    gallery_post_detail,
    gallery_post_view,
    gallery_post_vote,
    gallery_report,
)
from calculatorapi.views.notifications import notification_count, notification_list, notification_read
from calculatorapi.views.profile_card import profile_card_for_comment, profile_card_for_post
from calculatorapi.views.plan_gallery import plan_gallery_feed, plan_post_copy, plan_publish
from calculatorapi.views.pvp_gallery import pvp_gallery_feed, pvp_team_publish
from calculatorapi.views.guide_gallery import (
    community_guide_detail,
    community_guide_document,
    community_guide_publish,
    community_guide_start_over,
    community_guides,
    pvp_guide_gallery_feed,
)
from calculatorapi.views.gallery_lists import gallery_saved, gallery_upvoted
from calculatorapi.views.gallery_share import share_page, share_preview
from calculatorapi.views.plan_share import share_page as plan_share_page
from calculatorapi.views.plan_share import share_preview as plan_share_preview
from calculatorapi.views.guide_share import share_page as guide_share_page
from calculatorapi.views.guide_share import share_preview as guide_share_preview
from calculatorapi.views.banner_share import share_page as banner_share_page
from calculatorapi.views.banner_share import share_preview as banner_share_preview
from calculatorapi.views.faq_share import share_page as faq_share_page
from calculatorapi.views.social_auth import social_auth_start, social_auth_complete

router = routers.SimpleRouter(trailing_slash=False)
router.register(r"teamtrialranks", TeamTrialsRankViewSet, basename="teamtrialrank")
router.register(r"clubranks", ClubRankViewSet, basename="clubrank")
router.register(
    r"championsmeetingranks",
    ChampionsMeetingRankViewSet,
    basename="championsmeetingrank",
)
router.register(
    r"leagueofheroesranks",
    LeagueOfHeroesRankViewSet,
    basename="leagueofheroesrank",
)
router.register(r"leagueofheroes", LeagueOfHeroesViewSet, basename="leagueofheroes")
router.register(r"changelog", ChangelogEntryViewSet, basename="changelog")
# Public thank-you list for the home page. Read-only by construction — the
# viewset has no write actions at all, not merely permission-gated ones.
router.register(r"supporters", PatreonSupporterViewSet, basename="supporter")
# The uma catalogue as picker options (id, name, image), for the oshi picker
# on /account — a page that never loads /calculator-data. Read-only, public.
router.register(r"umas", UmaViewSet, basename="uma")

urlpatterns = [
    path("", include(router.urls)),
    # Logout for every kind of account: deletes the bearer token. There is no
    # password login here (the staff one went on 2026-10-15: it handed out a
    # token for a password alone, around the admin's second factor) and
    # intentionally no "register" route. Ordinary accounts use /auth/* below;
    # staff sign in at /admin. -> views/user.py
    path("logout", user_logout, name="logout"),
    # GET: who the caller is, and what they are entitled to. Authenticated-only
    # and never cached — it is the SPA's source of truth for "am I signed in?",
    # replacing a localStorage token check that could only describe the browser.
    # DELETE: remove the caller's account (staff refused). → views/account.py
    path("account", account_detail, name="account"),
    # A signed-in user's named pull plans. The banner ROWS are still saved by
    # PATCH /calculator-data (now carrying plan_id); these create, rename,
    # switch, copy and delete the plans themselves. -> views/plan_routes.py
    path("plans", plan_list, name="plan-list"),
    path("plans/<int:plan_id>", plan_detail, name="plan-detail"),
    # A plan's share link, open to anyone: a summary for the landing card, and
    # taking a copy. Both 404 unless the owner switched sharing on.
    # -> views/plan_public.py
    path("plans/public/<str:public_id>", public_plan_summary,
         name="public-plan-summary"),
    path("plans/public/<str:public_id>/copy", public_plan_copy,
         name="public-plan-copy"),
    # Attaching a provider identity to an account that is ALREADY signed in.
    # Separate from /auth/* above and deliberately so: those create accounts,
    # these must never. The signed state here is bound to the user it was minted
    # for. → views/account_linking.py
    path(
        "account/link/<str:provider>/start",
        account_link_start,
        name="account-link-start",
    ),
    path(
        "account/link/<str:provider>/complete",
        account_link_complete,
        name="account-link-complete",
    ),
    path(
        "account/link/<str:provider>",
        account_link_delete,
        name="account-link-delete",
    ),
    # Traffic beacon, pinged once per session by the SPA. Public and write-only
    # — the frontend is a separate static site, so this is the only way Django
    # learns that a page was loaded at all.
    path("visit", site_visit, name="site-visit"),
    # Trigger for the scheduled supporters sync, called by a GitHub Action.
    # Authorised by a shared secret header, and 404s entirely while
    # PATREON_SYNC_SECRET is unset. Cannot publish a name — see the view.
    path("patreon/sync", patreon_sync, name="patreon-sync"),
    # The daily masterdata check (a GitHub Action): which game data versions
    # exist on the CDN and which is live. Shared secret header, 404 while
    # GAME_DATA_SYNC_SECRET is unset. Touches no game content.
    path("game-data/versions", game_data_versions_view, name="game-data-versions"),
    # The Discord bot worker's routes: moderators' clicks on report cards and
    # their /mod commands. Shared secret header (X-Bot-Key), 404 while
    # BOT_API_SECRET is unset. A Discord moderator is recorded by name and
    # never gets an account. → views/bot_api.py
    path("bot/reports", bot_reports, name="bot-reports"),
    path("bot/blocked-terms", bot_blocked_term, name="bot-blocked-term"),
    path("bot/items/<str:kind>/<str:ref>", bot_item, name="bot-item"),
    path("bot/items/<str:kind>/<str:ref>/moderate", bot_moderate, name="bot-moderate"),
    path("bot/items/<str:kind>/<str:ref>/unblock", bot_unblock, name="bot-unblock"),
    path("bot/items/<str:kind>/<str:ref>/undo", bot_undo, name="bot-undo"),
    path("bot/messages", bot_message_claim, name="bot-message-claim"),
    path("bot/messages/<str:key>", bot_message, name="bot-message"),
    path("bot/queue", bot_queue, name="bot-queue"),
    path("bot/digest", bot_digest, name="bot-digest"),
    path("bot/health", bot_health, name="bot-health"),
    path("bot/database", bot_database, name="bot-database"),
    path("bot/upcoming", bot_upcoming, name="bot-upcoming"),
    path("bot/upkeep", bot_upkeep, name="bot-upkeep"),
    path("bot/queue/sync", bot_queue_sync, name="bot-queue-sync"),
    path("bot/queue/<str:thread_id>", bot_queue_entry, name="bot-queue-entry"),
    path("bot/queue/<str:thread_id>/move", bot_queue_move, name="bot-queue-move"),
    # The admin-editable pages and FAQ, in one public read-only response. The
    # frontend build bakes it into the prerendered HTML; a loaded page fetches
    # it once more to pick up edits made since. → views/site_content.py
    path("site-content", site_content, name="site-content"),
    # One event's PvP guide. <kind> is "cm" or "loh", checked by the view so an
    # unknown kind gets the same JSON 404 as an unknown event. Drafts 404 for
    # everyone but staff. → views/pvp_guide.py
    path("pvp-guides/<str:kind>/<int:event_id>", pvp_guide_detail, name="pvp-guide"),
    # The course map's real shape, fetched when a map is drawn, and its skill
    # zones, one map per course. → views/race_course.py
    path("race-courses/<int:course_id>/shape", race_course_shape, name="race-course-shape"),
    path("race-courses/<int:course_id>/skill-zones", race_course_skill_zones, name="race-course-skill-zones"),
    # A guide's comments, one thread per section (guide-comments-plan.md). → views/gallery.py
    path("pvp-guides/<str:kind>/<int:event_id>/comments", guide_comments, name="pvp-guide-comments"),
    # The site's guide editor: a guide as one document, by guide id. Editors
    # only (pvp_guide_editing.can_edit); every write leaves a revision, except the
    # changelog's, whose trail is in its entry.
    # → views/pvp_guide_editor.py
    path("pvp-guides", pvp_guide_create, name="pvp-guide-create"),
    path("pvp-guides/editable", pvp_guide_editable, name="pvp-guide-editable"),
    path("pvp-guides/<int:guide_id>", pvp_guide_editor_detail, name="pvp-guide-editor-detail"),
    path("pvp-guides/<int:guide_id>/document", pvp_guide_document_view, name="pvp-guide-document"),
    path("pvp-guides/<int:guide_id>/revisions", pvp_guide_revision_list, name="pvp-guide-revisions"),
    path(
        "pvp-guides/<int:guide_id>/revisions/<int:number>",
        pvp_guide_revision_detail, name="pvp-guide-revision",
    ),
    path("pvp-guides/<int:guide_id>/changelog", pvp_guide_changelog_list, name="pvp-guide-changelog"),
    path(
        "pvp-guides/<int:guide_id>/changelog/<int:entry_id>",
        pvp_guide_changelog_entry, name="pvp-guide-changelog-entry",
    ),
    path("pvp-guides/<int:guide_id>/actions/copy-from", pvp_guide_copy_from, name="pvp-guide-copy-from"),
    path(
        "pvp-guides/<int:guide_id>/actions/track-greens",
        pvp_guide_track_greens, name="pvp-guide-track-greens",
    ),
    # Admin mode: staff editing the site from the site, through the Django
    # admin's own forms. Staff only, and 404 to everyone else and while
    # SITE_ADMIN_ENABLED is off. The fixed names come before <resource>.
    # → views/site_admin.py, calculatorapi/site_admin/
    path("site-admin/schema", site_admin_schema, name="site-admin-schema"),
    path("site-admin/batch", site_admin_batch, name="site-admin-batch"),
    path("site-admin/images", site_admin_images, name="site-admin-images"),
    path("site-admin/changes", site_admin_changes, name="site-admin-changes"),
    path("site-admin/changes/<int:change_id>/revert", site_admin_revert, name="site-admin-revert"),
    path("site-admin/changes/batch/<uuid:batch_id>/revert", site_admin_revert_batch, name="site-admin-revert-batch"),
    path("site-admin/search", site_admin_search, name="site-admin-search"),
    path("site-admin/game-files/gachas", site_admin_game_gachas, name="site-admin-game-gachas"),
    path(
        "site-admin/game-files/race/<str:resource>/<int:number>",
        site_admin_game_race, name="site-admin-game-race",
    ),
    path("site-admin/pick/<str:resource>", site_admin_pick, name="site-admin-pick"),
    path("site-admin/attention", site_admin_attention, name="site-admin-attention"),
    path(
        "site-admin/attention/<str:check_key>/<int:object_id>",
        site_admin_attention_dismiss, name="site-admin-attention-dismiss",
    ),
    path("site-admin/bot-preview", site_admin_bot_preview, name="site-admin-bot-preview"),
    path("site-admin/timeline/events", site_admin_timeline_events, name="site-admin-timeline-events"),
    path("site-admin/lab/snapshot", site_admin_lab_snapshot, name="site-admin-lab-snapshot"),
    path("site-admin/lab/as-of", site_admin_lab_as_of, name="site-admin-lab-as-of"),
    path("site-admin/lab/dates", site_admin_lab_dates, name="site-admin-lab-dates"),
    path("site-admin/lab/dry-run", site_admin_lab_dry_run, name="site-admin-lab-dry-run"),
    path("site-admin/lab/publish", site_admin_lab_publish, name="site-admin-lab-publish"),
    path("site-admin/lab/scripts", site_admin_lab_scripts, name="site-admin-lab-scripts"),
    path("site-admin/lab/scripts/<int:script_id>", site_admin_lab_script, name="site-admin-lab-script"),
    path("site-admin/<str:resource>", site_admin_list, name="site-admin-list"),
    path("site-admin/<str:resource>/new", site_admin_new, name="site-admin-new"),
    path("site-admin/<str:resource>/actions/<str:name>", site_admin_action, name="site-admin-action"),
    path("site-admin/<str:resource>/<int:object_id>", site_admin_record, name="site-admin-record"),
    path(
        "site-admin/<str:resource>/<int:object_id>/delete",
        site_admin_delete_preview, name="site-admin-delete-preview",
    ),
    path(
        "site-admin/<str:resource>/<int:object_id>/impact",
        site_admin_impact, name="site-admin-impact",
    ),
    # The team builder's catalogue: umas, cards and skills with aptitudes and
    # skill links. Public, cached, fetched lazily. → views/pvp_catalogue.py
    path("pvp-catalogue", pvp_catalogue, name="pvp-catalogue"),
    # The Rankings page (/app/rankings), one route per tab, each built at
    # most once every half day. Whole for early access, cut for anyone else
    # (rankings_public.py). → views/rankings.py
    path("rankings/guides", rankings_guides, name="rankings-guides"),
    path("rankings/gallery/<str:kind>/<int:event_id>", rankings_gallery, name="rankings-gallery"),
    path("rankings/pull-plans", rankings_pull_plans, name="rankings-pull-plans"),
    path("rankings/pvp/<str:kind>/<int:event_id>", rankings_pvp, name="rankings-pvp"),
    path("rankings/players", rankings_players, name="rankings-players"),
    path("rankings/team-trials", rankings_team_trials, name="rankings-team-trials"),
    # The game's own banner list, for the pull history. → views/game_gacha.py
    path("game-gachas", game_gacha_list, name="game-gachas"),
    # One of our banners' full pool, for the planner's pull simulator. → views/gacha_pool.py
    path("gacha-pools/<str:kind>/<int:banner_id>", gacha_pool, name="gacha-pool"),
    # Team Trials' rule tables as the game's files give them: score lines,
    # bonuses, aptitude rates, Team Rank steps, classes. Public, browser-cached.
    # → views/team_trials.py
    path("team-trials/rules", team_trials_rules_view, name="team-trials-rules"),
    path("team-trials/sparks", team_trials_sparks_view, name="team-trials-sparks"),
    path("team-trials/affinity", team_trials_affinity_view, name="team-trials-affinity"),
    # A player's two Team Trials lineups (current and goal), each saved whole.
    path("team-trials/lineups", team_trials_lineup_list, name="team-trials-lineup-list"),
    path("team-trials/lineups/<str:kind>", team_trials_lineup_detail, name="team-trials-lineup-detail"),
    # The umas planned for each race (decks, parents), shared by both lineups.
    # `order` reorders one race's bench; a UUID converter never takes it.
    path(
        "team-trials/planned-runners/order", team_trials_planned_runner_order,
        name="team-trials-planned-runner-order",
    ),
    path(
        "team-trials/planned-runners/<uuid:key>", team_trials_planned_runner_detail,
        name="team-trials-planned-runner-detail",
    ),
    path("team-trials/weeks", team_trials_week_list, name="team-trials-week-list"),
    path("team-trials/weeks/<str:week_start>", team_trials_week_detail, name="team-trials-week-detail"),
    path("team-trials/matches", team_trials_match_list, name="team-trials-match-list"),
    path("team-trials/matches/skills", team_trials_match_skills, name="team-trials-match-skills"),
    path("team-trials/matches/<int:match_id>", team_trials_match_detail, name="team-trials-match-detail"),
    # Every skill a player may read about, and one skill in full: the Skills
    # page and the guide editor's picker. Public, cached. → views/skills.py
    path("skills", skill_list, name="skill-list"),
    path("skills/<int:game_id>", skill_detail, name="skill-detail"),
    # The Encyclopedia's uma and card pages. Public, cached. → views/encyclopedia.py
    path("encyclopedia/umas/<int:game_id>", encyclopedia_uma, name="encyclopedia-uma"),
    path("encyclopedia/cards/<int:game_id>", encyclopedia_card, name="encyclopedia-card"),
    # Every card's effects at its limit-break caps, for the card list's effect sort.
    path("encyclopedia/card-effects", encyclopedia_card_effects, name="encyclopedia-card-effects"),
    # The id of every Encyclopedia page, for the web build's documents and sitemap.
    path("encyclopedia/index", encyclopedia_index, name="encyclopedia-index"),
    # A signed-in player's Star Piece counts, goals and order (the Legend Races
    # page), read in /calculator-data. → views/star_pieces.py
    path("star-pieces", star_pieces, name="star-pieces"),
    # A signed-in player's PvP teams. Guests keep theirs on the device.
    # → views/pvp_team.py
    path("pvp-teams", pvp_team_list, name="pvp-team-list"),
    path("pvp-teams/<int:team_id>", pvp_team_detail, name="pvp-team-detail"),
    # A signed-in player's logged CM / LoH results, one row per ticket and one
    # for the final, addressed by slot. Account only. → views/pvp_run.py
    path("pvp-runs", pvp_run_history, name="pvp-run-history"),
    path("pvp-runs/<str:kind>/<int:event_id>", pvp_run_list, name="pvp-run-list"),
    path(
        "pvp-runs/<str:kind>/<int:event_id>/day/<int:day>/ticket/<int:ticket>",
        pvp_run_ticket, name="pvp-run-ticket",
    ),
    path("pvp-runs/<str:kind>/<int:event_id>/final", pvp_run_final, name="pvp-run-final"),
    # Many slots in one request, all or nothing ("Use Team 1 for all of them").
    path("pvp-runs/<str:kind>/<int:event_id>/slots", pvp_run_slots, name="pvp-run-slots"),
    # A signed-in player's veterans (the Collection page), and the import of a
    # game export. Account only. → views/trained_uma.py
    path("trained-umas", trained_uma_list, name="trained-uma-list"),
    path("trained-umas/import", trained_uma_import, name="trained-uma-import"),
    # Keeps one veteran found by her Partner ID; it never does the lookup.
    path("trained-umas/lookup", trained_uma_lookup, name="trained-uma-lookup"),
    # Many veterans in one request (?ids=1,2,3). A word, so it can never be
    # taken for the <int> id below.
    path("trained-umas/details", trained_uma_details, name="trained-uma-details"),
    # Who holds which spark, for every veteran at once: the pickers' spark filters.
    path("trained-umas/sparks", trained_uma_sparks, name="trained-uma-sparks"),
    path("trained-umas/<int:veteran_id>", trained_uma_detail, name="trained-uma-detail"),
    # A Partner ID lookup: asked for, then polled. Early access. A <str>, never
    # <int>: a Partner ID can start with 0. → views/partner_lookup.py
    path("partner-lookups", partner_lookup_list, name="partner-lookup-list"),
    path("partner-lookups/<str:partner_id>", partner_lookup_detail, name="partner-lookup-detail"),
    # What a signed-in player pulled on each banner, and picked with each
    # selector (the Collection's Pulls). Account only. → views/pull_record.py
    path("pull-records", pull_record_list, name="pull-record-list"),
    path("pull-records/import", pull_record_import, name="pull-record-import"),
    path("pull-records/gacha/<int:target_id>", pull_record_detail, {"kind": "gacha"}, name="pull-record-gacha"),
    path("pull-records/product/<int:target_id>", pull_record_detail, {"kind": "product"}, name="pull-record-product"),
    # What a signed-in player owns (the Collection's Umas and Support cards),
    # and the import of a game export. Account only. → views/roster.py
    path("roster", roster_detail, name="roster"),
    path("roster/import", roster_import, name="roster-import"),
    path("roster/<str:kind>", roster_clear, name="roster-clear"),
    # A person's card, reached through something they posted. → views/profile_card.py
    path("profile-cards/post/<str:public_id>", profile_card_for_post, name="profile-card-post"),
    path("profile-cards/comment/<int:comment_id>", profile_card_for_comment, name="profile-card-comment"),
    # The PvP gallery: posting a team and one event's ranked feed.
    # → views/pvp_gallery.py
    path("pvp-teams/<int:team_id>/publish", pvp_team_publish, name="pvp-team-publish"),
    path("pvp-gallery/<str:kind>/<int:event_id>", pvp_gallery_feed, name="pvp-gallery-feed"),
    # Community plans: posting a plan, the feed, and copying a posted plan.
    # Early access first. → views/plan_gallery.py
    path("plans/<int:plan_id>/publish", plan_publish, name="plan-publish"),
    path("plan-gallery", plan_gallery_feed, name="plan-gallery-feed"),
    path("plan-gallery/posts/<str:public_id>/copy", plan_post_copy, name="plan-post-copy"),
    # Community guides: players' own PvP guides, written, posted and listed by
    # event. Early access first. → views/guide_gallery.py
    path("community-guides", community_guides, name="community-guides"),
    path("community-guides/<int:guide_id>", community_guide_detail, name="community-guide-detail"),
    path("community-guides/<int:guide_id>/document", community_guide_document, name="community-guide-document"),
    path("community-guides/<int:guide_id>/start-over", community_guide_start_over, name="community-guide-start-over"),
    path("community-guides/<int:guide_id>/publish", community_guide_publish, name="community-guide-publish"),
    path("pvp-guide-gallery/<str:kind>/<int:event_id>", pvp_guide_gallery_feed, name="pvp-guide-gallery-feed"),
    # One gallery post, whatever gallery it is in: read, take down, vote,
    # count a view, copy. → views/gallery.py
    path("gallery/my-posts", gallery_my_posts, name="gallery-my-posts"),
    path("gallery/saved", gallery_saved, name="gallery-saved"),
    path("gallery/upvoted", gallery_upvoted, name="gallery-upvoted"),
    path("gallery/posts/<str:public_id>", gallery_post_detail, name="gallery-post-detail"),
    path("gallery/posts/<str:public_id>/vote", gallery_post_vote, name="gallery-post-vote"),
    path("gallery/posts/<str:public_id>/save", gallery_post_save, name="gallery-post-save"),
    path("gallery/posts/<str:public_id>/view", gallery_post_view, name="gallery-post-view"),
    path("gallery/posts/<str:public_id>/copy", gallery_post_copy, name="gallery-post-copy"),
    path("gallery/posts/<str:public_id>/comments", gallery_post_comments, name="gallery-post-comments"),
    path("gallery/comments/<int:comment_id>", gallery_comment_detail, name="gallery-comment-detail"),
    path("gallery/comments/<int:comment_id>/vote", gallery_comment_vote, name="gallery-comment-vote"),
    path("gallery/reports", gallery_report, name="gallery-report"),
    # The bell: comments on your posts and replies to you. → views/notifications.py
    path("notifications", notification_list, name="notifications"),
    path("notifications/count", notification_count, name="notifications-count"),
    path("notifications/read", notification_read, name="notifications-read"),
    # A gallery post's permanent link and its link-preview picture. Served
    # at /post on the SITE's host, not under /api: an ingress rule in
    # .do/app.yaml sends /post here. → views/gallery_share.py
    path("post/<str:public_id>", share_page, name="gallery-share"),
    path("post/<str:public_id>/preview.jpg", share_preview, name="gallery-share-preview"),
    # A shared plan's link, the same way: /plan on the site's host, sent here
    # by its own ingress rule, then on to the landing card at /app/<id>.
    # → views/plan_share.py
    path("plan/<str:public_id>", plan_share_page, name="plan-share"),
    path("plan/<str:public_id>/preview.jpg", plan_share_preview, name="plan-share-preview"),
    # A guide's link (/guide/cm-21), the same way again: its own ingress rule,
    # then on to /app/pvp?event=cm-21. → views/guide_share.py
    path("guide/<str:ref>", guide_share_page, name="guide-share"),
    path("guide/<str:ref>/preview.jpg", guide_share_preview, name="guide-share-preview"),
    # A Timeline banner's link (/banner/73), the same way: its own ingress
    # rule, then on to /app/timeline?focus=banner-73. → views/banner_share.py
    path("banner/<str:ref>", banner_share_page, name="banner-share"),
    path("banner/<str:ref>/preview.jpg", banner_share_preview, name="banner-share-preview"),
    # A FAQ question's link (/help/<slug>), on to /faq#<slug>. Not
    # /faq/<slug>: an ingress rule for /faq would take the FAQ page too.
    # → views/faq_share.py
    path("help/<str:slug>", faq_share_page, name="faq-share"),
    # Social sign-in (Google / Discord). The <provider> segment is validated by
    # the view against oauth.SUPPORTED_PROVIDERS rather than by a URL regex, so
    # an unknown provider gets a JSON 404 instead of Django's HTML one.
    path("auth/<str:provider>/start", social_auth_start, name="social-auth-start"),
    path("auth/social", social_auth_complete, name="social-auth-complete"),
    # Must come BEFORE admin.site.urls — the admin URLconf ends in a
    # catch-all that would 404 this path. admin_view() makes the page
    # staff-only (redirects everyone else to the admin login).
    path(
        "admin/analytics/",
        admin.site.admin_view(analytics_dashboard),
        name="admin-analytics",
    ),
    # Same placement rule as analytics above: before admin.site.urls, and
    # admin_view() makes it staff-only. Feeds the "choose an existing image"
    # picker on the content change forms.
    path(
        "admin/image-library/",
        admin.site.admin_view(admin_image_library),
        name="admin-image-library",
    ),
    # One Partner ID lookup, to try the client on the real server. Same
    # placement rule, and staff-only the same way.
    path(
        "admin/partner-lookup-check/",
        admin.site.admin_view(partner_lookup_check),
        name="admin-partner-lookup-check",
    ),
    # The admin's autocomplete JSON, with each result's picture added so the
    # uma, card and skill pickers can show one (calculatorapi/admin_pvp.py).
    # Before admin.site.urls: same path as the admin's own "autocomplete/",
    # so reverse("admin:autocomplete") still names it and this view answers.
    path(
        "admin/autocomplete/",
        admin.site.admin_view(PictureAutocompleteJsonView.as_view(admin_site=admin.site)),
        name="admin-autocomplete-pictures",
    ),
    path("admin/", admin.site.urls),
    path(
        "calculator-data",
        CalculatorViewSet.as_view(
            {"get": "get_calculator_data", "patch": "update_calculator_data"}
        ),
        name="calculator-data",
    ),
    # The OpenAPI schema, and Swagger UI over it. Both public. The docs page
    # fetches the schema by a RELATIVE url on purpose: production serves this
    # API under /api and strips the prefix, so the absolute /schema that
    # reverse() would produce lands on the static site instead.
    path("schema", SpectacularAPIView.as_view(), name="schema"),
    path("docs", SpectacularSwaggerView.as_view(url="schema"), name="api-docs"),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
