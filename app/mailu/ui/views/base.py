from mailu import models, utils
from mailu.ui import ui, forms, access

from flask import current_app as app
import flask
import flask_login
import hmac
import time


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


SSO_CHOICE_KEY = 'mailu-sso-choice'
SSO_CHOICE_TTL = 600


def sso_choice_url(identity, mailbox, stamp):
    """ link from the chooser back to /sso/proxy, signed for this identity """
    return flask.url_for('.sso_proxy', mailbox=mailbox, ts=stamp,
        sig=utils.sign(SSO_CHOICE_KEY, identity, mailbox, stamp))


@ui.route('/sso/proxy', methods=['GET'])
def sso_proxy():
    """ Log in a mailbox the authenticating proxy's identity may open.

    Only this path sits behind the proxy; /login keeps working with the
    mailbox password. Accounts are never created here. The identity may open
    the enabled mailbox with its own address and every enabled mailbox that
    lists it in sso_identities (User.sso_candidates). One candidate logs in
    straight away; several get a chooser whose links come back here with
    ?mailbox=, so the choice passes the proxy and the secret check again and
    is re-checked against this request's candidates. The links are signed for
    the identity and expire, so a third-party page cannot pick a mailbox for
    a visitor (login CSRF); an unsigned or stale pick shows the chooser again.
    """
    if not app.config.get('SSO_PROXY_SECRET'):
        flask.abort(404)
    identity = sso_proxy_user(app.config, flask.request.headers)
    if identity is None:
        app.logger.warning('SSO proxy login refused: missing or wrong secret header')
        flask.abort(403)
    candidates = models.User.sso_candidates(identity)
    if not candidates:
        app.logger.warning('SSO proxy login refused: no enabled mailbox %s', identity)
        flask.flash('There is no mailbox for %s' % identity, 'error')
        return flask.render_template('login.html', form=forms.LoginForm()), 403
    args = flask.request.args
    user = None
    if 'mailbox' in args:
        chosen = args['mailbox'].strip().lower()
        user = next((cand for cand in candidates if cand.email == chosen), None)
        if user is None:
            app.logger.warning('SSO proxy login refused: %s may not open %s', identity, chosen)
            flask.abort(403)
        if not utils.signed_recently(args.get('sig'), args.get('ts'), SSO_CHOICE_KEY,
                                     identity, chosen, window=SSO_CHOICE_TTL):
            user = None
    elif len(candidates) == 1:
        user = candidates[0]
    if user is None:
        stamp = str(int(time.time()))
        choices = [(cand, sso_choice_url(identity, cand.email, stamp)) for cand in candidates]
        response = flask.make_response(flask.render_template('sso_choose.html',
            identity=identity, choices=choices))
        # the links carry a signature: keep them out of caches and referrers
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response
    flask.session.regenerate()
    flask_login.login_user(user)
    flask.session['sso_proxy'] = True
    # Audit line. Logged as a warning because production runs LOG_LEVEL=WARNING.
    app.logger.warning('SSO proxy login: %s as %s', identity, user.email)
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
