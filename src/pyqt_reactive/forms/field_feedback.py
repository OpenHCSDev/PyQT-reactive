"""Native refusal display shared by declared rows and parameter forms."""

from abc import ABC, abstractmethod

from formbridge.forms.form_following import FollowedValueView
from pyqt_reactive.theming import StatusColorRole
from pyqt_reactive.widgets.status_line import NoticeLine


class FieldFeedback:
    """Keep a field's refusal visible until correction or Reset clears it."""

    feedback: NoticeLine

    def display_feedback(self, text: str) -> None:
        self.feedback.show_status(text, StatusColorRole.ERROR)
        self.feedback.setVisible(bool(text))

    def clear_feedback(self) -> None:
        self.display_feedback("")

    @property
    def refused(self) -> bool:
        """Whether the native field is still displaying a refusal."""
        return bool(self.feedback.text())


class FieldChrome(ABC):
    """Field editors and label refresh available while building a form."""

    field_editors: dict[str, FieldFeedback]

    @abstractmethod
    def update_label_styling(self, param_name: str) -> None:
        """Refresh the label after its native editor is built."""
        raise NotImplementedError


class FeedbackValueView(FieldFeedback, FollowedValueView):
    """A followed value whose native feedback reports whether it was refused."""
