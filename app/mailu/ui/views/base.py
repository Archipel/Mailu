from mailu import models
from mailu.ui import ui, forms, access

from flask import current_app as app
import flask
import flask_login
import hmac


@ui.route('/', methods=["GET"])
@access.authenticated
def index():
    return flask.redirect(flask.url_for('.user_settings'))


@ui.route('/login', methods=['GET', 'POST'])
def login():
    form = forms.LoginForm()
    if form.validate_on_submit():
        user = models.User.login(form.email.data, form.pw.data)
        if user:
            flask.session.regenerate()
            flask_login.login_user(user)
            endpoint = flask.request.args.get('next', '.index')
            return flask.redirect(flask.url_for(endpoint)
                or flask.url_for('.index'))
        else:
            flask.flash('Wrong e-mail or password', 'error')
    return flask.render_template('login.html', form=form)


def sso_proxy_user(config, headers):
    """ Mailbox address asserted by the authenticating proxy, or None.

    The address is only believed when the request also carries the shared
    secret, so a client that reaches the admin by another route cannot log in
    by sending the user header itself. Returns None when the feature is off.
    """
    secret = str(config.get('SSO_PROXY_SECRET') or '')
    if not secret:
        return None
    sent = headers.get(config['SSO_PROXY_SECRET_HEADER'], '')
    if not hmac.compare_digest(sent.encode('utf-8'), secret.encode('utf-8')):
        return None
    email = headers.get(config['SSO_PROXY_USER_HEADER'], '').strip().lower()
    return email or None


@ui.route('/sso/proxy', methods=['GET'])
def sso_proxy():
    """ Log in the mailbox the authenticating proxy vouches for.

    Only this path sits behind the proxy; /login keeps working with the
    mailbox password. Accounts are never created here: the address must be an
    existing, enabled mailbox.
    """
    if not app.config.get('SSO_PROXY_SECRET'):
        flask.abort(404)
    email = sso_proxy_user(app.config, flask.request.headers)
    if email is None:
        app.logger.warning('SSO proxy login refused: missing or wrong secret header')
        flask.abort(403)
    user = models.User.get(email)
    if not (user and user.enabled):
        app.logger.warning('SSO proxy login refused: no enabled mailbox %s', email)
        flask.flash('There is no mailbox for %s' % email, 'error')
        return flask.render_template('login.html', form=forms.LoginForm()), 403
    flask.session.regenerate()
    flask_login.login_user(user)
    flask.session['sso_proxy'] = True
    # Audit line. Logged as a warning because production runs LOG_LEVEL=WARNING.
    app.logger.warning('SSO proxy login: %s', email)
    return flask.redirect(flask.url_for('.index'))


@ui.route('/logout', methods=['GET'])
@access.authenticated
def logout():
    via_sso = flask.session.get('sso_proxy')
    flask_login.logout_user()
    flask.session.destroy()
    if via_sso and app.config.get('SSO_PROXY_LOGOUT_URL'):
        return flask.redirect(app.config['SSO_PROXY_LOGOUT_URL'])
    return flask.redirect(flask.url_for('.index'))


@ui.route('/announcement', methods=['GET', 'POST'])
@access.global_admin
def announcement():
    form = forms.AnnouncementForm()
    if form.validate_on_submit():
        for user in models.User.query.all():
            user.sendmail(form.announcement_subject.data,
                form.announcement_body.data)
        # Force-empty the form
        form.announcement_subject.data = ''
        form.announcement_body.data = ''
        flask.flash('Your announcement was sent', 'success')
    return flask.render_template('announcement.html', form=form)

@ui.route('/webmail', methods=['GET'])
def webmail():
    return flask.redirect(app.config['WEB_WEBMAIL'])

@ui.route('/client', methods=['GET'])
def client():
    return flask.render_template('client.html')
