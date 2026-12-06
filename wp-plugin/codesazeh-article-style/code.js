/* Adds a language label and a "Copy" button to every <div class="cs-code"> block. */
document.addEventListener('DOMContentLoaded', function () {
  document.querySelectorAll('.cs-code').forEach(function (box) {
    var code = box.querySelector('code');
    if (!code || box.querySelector('.cs-code-bar')) { return; }

    var bar = document.createElement('div');
    bar.className = 'cs-code-bar';

    var label = document.createElement('span');
    label.textContent = (box.getAttribute('data-lang') || 'code').toUpperCase();

    var button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Copy';
    button.addEventListener('click', function () {
      var text = code.textContent;
      var done = function () {
        button.textContent = 'Copied ✓';
        setTimeout(function () { button.textContent = 'Copy'; }, 1800);
      };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(done);
      } else {                                   // old browsers / non-https
        var area = document.createElement('textarea');
        area.value = text; document.body.appendChild(area); area.select();
        document.execCommand('copy'); document.body.removeChild(area); done();
      }
    });

    bar.appendChild(label);
    bar.appendChild(button);
    box.insertBefore(bar, box.firstChild);
  });
});
