from django.db import models


class TeamTrialsRank(models.Model):
    name = models.CharField(max_length=255)
    income_amount = models.IntegerField()

    class Meta:
        # Proper-noun casing (the default reads "team trials ranks").
        verbose_name = "Team Trials rank"
        verbose_name_plural = "Team Trials ranks"

    def __str__(self):
        return str(self.name) if self.name else "Unnamed Rank"
