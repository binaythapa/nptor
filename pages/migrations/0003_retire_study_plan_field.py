from django.db import migrations


class Migration(migrations.Migration):
    """Retire Testimonial.study_plan from ORM state without dropping the DB column."""

    dependencies = [
        ("pages", "0002_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name="testimonial",
                    name="study_plan",
                ),
            ],
            database_operations=[],
        ),
    ]
