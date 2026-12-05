// The public guide describes the existing app. Commands and destinations are fixed.
export const guideTopics = [
 ['first-record'], ['account','/account'], ['today','/app'], ['tasks'], ['calendar'], ['notes'],
 ['finances'], ['statement'], ['import'], ['family'], ['notifications'], ['security'],
 ['telegram'], ['services'], ['installation','/download']
];

export const guideCopy = {
 ru:{
  title:'Руководство по ULADIM', lead:'Начните с одного дела. Здесь собраны шаги для работы в браузере, на Android и в Telegram.',
  contents:'Содержание', open:'Открыть ULADIM', signIn:'Войти или зарегистрироваться', download:'Приложения и установка',
  topics:{
   'first-record':['Начало работы'],
   account:['Регистрация и вход',
    'Нажмите «Войти». Для нового аккаунта выберите «Создать аккаунт», укажите почту и пароль, затем подтвердите почту кодом из письма. Если регистрация по приглашениям, понадобится приглашение.',
    'Чтобы открыть свои записи, войдите под той же почтой. Для входа через Google выберите тот же Google-аккаунт, если кнопка Google доступна. При двухфакторной защите введите код из приложения-аутентификатора.',
    'Подключайте дополнительные способы входа из своего аккаунта в «Профиль → Аккаунт и приватность». Вход через Telegram подключается отдельно от чата. Если для него требуется пароль ULADIM, а вы входили только через Google, задайте пароль через «Забыли пароль?» для подтверждённой почты.'
   ],
   today:['Сегодня',
    'Откройте «Сегодня» и проверьте название пространства вверху. На экране видны ближайшие события, задачи, заметки и краткая сводка финансов этого пространства.',
    'Введите короткое название в быстром поле задачи или откройте «Добавить задачу» для полной формы. Чтобы продолжить работу, откройте запись или нужный раздел из меню.'
   ],
   tasks:['Задачи',
    'Откройте «Задачи» и нажмите «Добавить задачу». Введите название. По необходимости укажите срок и детали, затем сохраните.',
    'Отметьте выполнение в списке. Чтобы найти запись, используйте поиск или фильтры. Откройте саму задачу для правки или удаления. Для общей задачи проверьте пространство, видимость и исполнителя.'
   ],
   calendar:['Календарь',
    'Выберите «Месяц», «Неделя» или «День». Нажмите нужную дату либо воспользуйтесь стрелками, затем добавьте событие.',
    'Укажите время и часовой пояс или включите «Весь день». Для повторения уточните правило и дату окончания. Откройте событие, чтобы изменить или удалить его.'
   ],
   notes:['Заметки',
    'Откройте «Заметки» и добавьте запись. Введите текст и сохраните. На телефоне раздел может находиться в меню «Ещё».',
    'Откройте заметку для правки или удаления. Перед сохранением проверьте пространство и доступ к ней.'
   ],
   finances:['Финансы, счета и бюджеты',
    'В «Счета» создайте кошелёк или банковский счёт, укажите валюту и начальный остаток. Это записи для учёта. Деньги в банке остаются на месте.',
    'В «Операции» нажмите «Добавить операцию». Выберите расход, доход или перевод, укажите дату, сумму и счёт. Для перевода нужны два разных счёта.',
    'В «Бюджеты» задайте лимит, валюту и период. Сверяйте остатки и операции по каждой валюте. Поиск, период и счёт в фильтрах помогают найти запись.'
   ],
   statement:['Импорт банковской выписки',
    'Проверьте пространство и добавьте счёт нужной валюты. Откройте «Операции → Импортировать выписку». Выберите файл банка. Поддерживаются CSV, XLSX и некоторые текстовые PDF.',
    'Проверьте счёт, валюту, даты, знаки сумм и совпадения. Если порядок дня и месяца неясен, выберите его в предпросмотре. Отметьте нужные операции и нажмите «Импортировать выбранное».',
    'Если PDF отсканирован, защищён паролем или читается неверно, скачайте CSV или XLSX в банке. Проверьте результат в «Операциях» до повторной загрузки.'
   ],
   import:['Перенос задач, заметок и календаря'],
   family:['Семейное пространство',
    'В «Семья и участники» создайте семейное пространство. Пригласите взрослого или создайте профиль ребёнка. Взрослый получает доступ после принятия приглашения.',
    'Владелец управляет пространством и доступом. У взрослого есть доступ к разрешённым общим записям. Ребёнку доступны только назначенные ему записи в пределах его роли.',
    'Переключайте личное и семейное пространство вверху. Перед добавлением общей записи проверьте, кому она будет видна. Текущие условия доступа к семье смотрите в «Тарифах».'
   ],
   notifications:['Уведомления',
    'В «Профиль → Уведомления» включите нужные напоминания. Для браузера разрешите уведомления на устройстве. Для событий проверьте часовой пояс и за сколько времени напомнить.',
    'Если Telegram подключён, разрешите доставку в чат отдельно. Для задач, календаря и бюджетов можно выбрать браузер, Telegram, оба канала или только историю. Для бюджетов также включите предупреждения о лимите.',
    'История доступна по значку колокольчика. Проверьте разрешения устройства, если уведомление видно в истории, но не всплыло.'
   ],
   security:['Профиль и безопасность',
    'В «Профиль» проверьте почту и личные данные. В разделе оформления выберите язык и тему. В «Устройства и сессии» отзывайте доступ устройств, которыми больше не пользуетесь.',
    'В «Аккаунт и приватность» можно настроить двухфакторную защиту. Сохраните резервные коды в безопасном месте. Для восстановления пароля выберите «Забыли пароль?» на экране входа.',
    'Скачайте доступные записи через экспорт в профиле. Удаление аккаунта и запрос восстановления записей — разные действия. Восстановление возможно, только если пункт доступен и запись ещё можно вернуть. За помощью откройте «Поддержка».'
   ],
   telegram:['Telegram и Mini App',
    'Подтвердите почту. На сайте откройте «Профиль → Уведомления → Telegram», создайте ссылку и запустите личный чат с ботом. Введите восемь цифр из чата в том же окне ULADIM, где создали ссылку. Код действует десять минут. Если настройки Telegram нет, подключение сейчас недоступно.',
    'Нажмите «Открыть ULADIM» в меню или в новом сообщении бота. При действующей связи Mini App сразу открывает ваш аккаунт. Если старая ссылка открыла форму входа, отправьте боту /start uladim_open и нажмите новую кнопку в чате.',
    'В чате /task текст создаёт личную задачу. Если разрешить доступ к задачам, заметкам и календарю, /tasks покажет до шести незавершённых задач с кнопками выполнения, /note текст сохранит заметку, /notes покажет последние заметки, а /calendar — события на семь дней.',
    'Для /balance и /transactions отдельно разрешите просмотр финансов. Чтобы записывать расходы и доходы, включите «Финансы в Telegram» и настройте личные счета. Например, отправьте «кофе 300 ₽» или «+500 ₽». Проверьте предложенные сумму, тип и счёт. Неясная оплата требует выбора и подтверждения. При включённых финансах начинайте задачи с /task.',
    'Быстрый режим может сохранить понятный расход или доход сразу, если вы включили автосохранение и валюта совпадает со счётом. В подробном режиме выберите категорию, способ оплаты и счёт, затем подтвердите.',
    'Семейные дела, правки записей и создание событий выполняйте в Mini App. Команды /family, /event, /import и /export открывают нужный раздел. Если не удаётся выбрать или скачать файл в Telegram, используйте «Открыть в браузере». Чтобы отключить чат, используйте настройки ULADIM или отправьте /disconnect. Команда сразу отключает чат. Уже доставленные сообщения можно удалить в Telegram.'
   ],
   services:['Приглашения, тарифы и поддержка',
    'Чтобы поделиться ULADIM, откройте «Профиль → Пригласить друзей» и скопируйте свою ссылку. Для доступа к семейным записям используйте отдельное приглашение в разделе семьи.',
    'Текущие условия смотрите в «Тарифах». За помощью откройте «Поддержка» в профиле. Укажите действие и сообщение об ошибке. Проверяйте ответы там же.'
   ],
   installation:['Браузер и Android',
    'На телефоне, планшете или компьютере используйте сайт. В меню браузера можно добавить значок на домашний экран. Отдельного приложения для iPhone и iPad пока нет.',
    'Для Android на странице установки нажмите «Скачать APK для Android», когда кнопка доступна. Откройте скачанный файл на телефоне. Для обновления устанавливайте новую версию поверх прежней.',
    'Проверьте аккаунт и пространство на каждом устройстве. Для синхронизации нужен интернет. Вход в Android сам по себе не переносит все записи, сохранённые только на устройстве. Сделайте резервную копию перед переносом.'
   ]
  }
 },
 en:{
  title:'ULADIM guide', lead:'Start with one thing. Find steps for using ULADIM in your browser, on Android and in Telegram.',
  contents:'Contents', open:'Open ULADIM', signIn:'Sign in or create an account', download:'Apps and installation',
  topics:{
   'first-record':['Getting started'],
   account:['Create an account and sign in',
    'Select Sign in. For a new account, choose Create account, enter your email and password, then confirm your email with the code we send you. If sign-ups are invite-only, you will need an invitation.',
    'Use the same email to see your existing records. If Google sign-in is available, choose the same Google account you used before. If you enabled two-step verification, enter the code from your authenticator app.',
    'To connect another sign-in method, open Profile → Account & privacy while signed in. Telegram Login is separate from linking the chat. If Telegram Login requires an ULADIM password and you have used only Google, use Forgot your password? with your verified email to set one.'
   ],
   today:['Today',
    'Open Today and check the space name at the top. You can see upcoming events, tasks, notes and a short finance summary for that space.',
    'Type a short title in the quick task field or choose Add task to open the full form. Select a record or open a section from the menu to continue.'
   ],
   tasks:['Tasks',
    'Open Tasks and select Add task. Enter a title and add a due date or details if you need them. Save the task.',
    'Mark tasks done in the list. Use search or filters to find a task. Open it to edit or delete it. For shared tasks, check the space, who can see it and who is assigned.'
   ],
   calendar:['Calendar',
    'Choose Month, Week or Day. Select a date or use the arrows, then add an event.',
    'Set the time and time zone or choose All day. For a repeating event, check how often it repeats and when it ends. Open an event to edit or delete it.'
   ],
   notes:['Notes',
    'Open Notes and add a note. Enter the text and save. On phones, Notes may be under More.',
    'Open a note to edit or delete it. Check the space and who can see it before saving.'
   ],
   finances:['Finances, accounts and budgets',
    'In Accounts, add a wallet or bank account with its currency and starting balance. This is your own record. It does not move money at your bank.',
    'In Transactions, select Add transaction. Choose expense, income or transfer and enter the date, amount and account. A transfer needs two different accounts.',
    'In Budgets, set a limit, currency and period. Check balances and transactions separately for each currency. Use search, dates or the account filter to find a transaction.'
   ],
   statement:['Import a bank statement',
    'Check the space and add an account in the right currency. Open Transactions → Import statement and choose the file from your bank. CSV, XLSX and some text PDFs are supported.',
    'Check the account, currency, dates, amount signs and matches. If the day and month could be reversed, choose the correct order in the preview. Select the transactions you want and choose Import selected.',
    'If a PDF is scanned, password-protected or reads incorrectly, download a CSV or XLSX from your bank. Check Transactions before importing again.'
   ],
   import:['Move tasks, notes and calendar entries'],
   family:['Family space',
    'Open Family and members to create a family space. Invite an adult or set up a child profile. An invited adult gets access after accepting the invitation.',
    'The owner manages the space and access. Adults can see shared records they have permission to see. Children see assigned records within the limits of their role.',
    'Switch between personal and family spaces at the top. Check who can see a shared entry before saving it. See Plans for the current terms of family access.'
   ],
   notifications:['Notifications',
    'In Profile → Notifications, turn on the reminders you want. Allow browser notifications on your device. Check the time zone and how early you want an event reminder.',
    'If Telegram is connected, allow chat delivery separately. For tasks, calendar events and budgets, choose browser, Telegram, both, or history only. Turn on budget limit alerts if you want them.',
    'Open the bell icon to see your notification history. If a notification appears there but did not pop up, check your device permissions.'
   ],
   security:['Profile and security',
    'Review your email and personal details in Profile. Use appearance settings to choose a language and theme. In Devices & sessions, remove access for devices you no longer use.',
    'Set up two-step verification in Account & privacy. Keep your backup codes somewhere safe. If you forget your password, choose Forgot your password? on the sign-in screen.',
    'Use the export option in Profile to download your available records. Deleting your account and recovering records are separate actions. Recovery works only when the option is available and the record can still be restored. Open Support if you need help.'
   ],
   telegram:['Telegram and Mini App',
    'Verify your email. On the site, open Profile → Notifications → Telegram, create a link and start the private bot chat. Enter the eight-digit code in the same ULADIM window that created the link. The code lasts ten minutes. If you do not see Telegram settings, pairing is currently unavailable.',
    'Select Open ULADIM from the bot menu or a new bot message. With an active link, the Mini App opens your account directly. If an old link shows a sign-in form, send /start uladim_open to the bot and use the new chat button.',
    'In chat, /task followed by text creates a personal task. If you allow access to tasks, notes and calendar, /tasks lists up to six unfinished tasks with Done buttons, /note followed by text saves a note, /notes shows recent notes and /calendar shows the next seven days.',
    'Allow financial reads separately for /balance and /transactions. To record expenses and income, turn on Finances in Telegram and set up personal accounts. Try “coffee 300 RUB” or “+500 RUB”. Check the suggested amount, type and account. Unclear payment wording requires a choice and confirmation. With finance capture on, start tasks with /task.',
    'Quick mode can save a clear expense or income immediately if you enabled auto-save and the currency matches the account. In detailed mode, choose a category, payment method and account, then confirm.',
    'Use the Mini App for family work, editing records and creating events. The /family, /event, /import and /export commands open those sections. If you have trouble selecting or downloading a file in Telegram, choose Open in browser. To disconnect the chat, use ULADIM settings or send /disconnect. The command disconnects the chat immediately. You can delete previously delivered messages in Telegram.'
   ],
   services:['Invitations, plans and support',
    'To share ULADIM, open Profile → Invite friends and copy your link. To share family records, send a separate invitation from the family section.',
    'See Plans for current terms. For help, open Support in Profile. Describe what you did and any error you saw. Check for replies in the same section.'
   ],
   installation:['Browser and Android',
    'Use the site on a phone, tablet or computer. Your browser menu can add an icon to your home screen. A separate iPhone or iPad app is currently unavailable.',
    'For Android, select Download APK for Android on the installation page when the button is available. Open the downloaded file on your phone. Install updates over the existing app.',
    'Check the account and space on each device. Sync needs an internet connection. Signing in on Android alone does not move all records saved only on that device. Back up your records before moving them.'
   ]
  }
 },
 'uz-Latn':{
  title:'ULADIM qo‘llanmasi', lead:'Bitta ishdan boshlang. Brauzer, Android va Telegram uchun yo‘l-yo‘riqlar shu yerda.',
  contents:'Mundarija', open:'ULADIMni ochish', signIn:'Kirish yoki ro‘yxatdan o‘tish', download:'Ilovalar va o‘rnatish',
  topics:{
   'first-record':['Ishni boshlash'],
   account:['Ro‘yxatdan o‘tish va kirish',
    '«Kirish»ni bosing. Yangi hisob uchun «Hisob yaratish»ni tanlang, elektron pochtangiz va parolingizni kiriting. Xatdagi kod bilan pochtangizni tasdiqlang. Ro‘yxatdan o‘tish taklif bilan bo‘lsa, taklifnoma kerak.',
    'Avvalgi yozuvlaringizni ko‘rish uchun o‘sha pochta bilan kiring. Google tugmasi mavjud bo‘lsa, oldin ishlatgan Google hisobini tanlang. Ikki bosqichli himoya yoqilgan bo‘lsa, tasdiqlash ilovasidagi kodni kiriting.',
    'Kirishning qo‘shimcha usulini hisobingizdagi «Profil → Hisob va maxfiylik» bo‘limida ulang. Telegram orqali kirish chatni ulashdan alohida. ULADIM paroli kerak bo‘lsa va avval faqat Google bilan kirgan bo‘lsangiz, tasdiqlangan pochta uchun «Parolni unutdingizmi?» orqali parol yarating.'
   ],
   today:['Bugun',
    '«Bugun»ni oching va yuqoridagi makon nomini tekshiring. Shu makondagi yaqin tadbirlar, vazifalar, qaydlar va qisqa moliyaviy xulosa ko‘rinadi.',
    'Tezkor maydonga vazifa nomini yozing yoki to‘liq shakl uchun «Vazifa qo‘shish»ni bosing. Davom etish uchun yozuvni yoki menyudan kerakli bo‘limni oching.'
   ],
   tasks:['Vazifalar',
    '«Vazifalar»ni ochib, «Vazifa qo‘shish»ni bosing. Nomini yozing. Kerak bo‘lsa muddat va tafsilotlarni kiritib, saqlang.',
    'Bajarilgan vazifani ro‘yxatda belgilang. Qidiruv yoki filtrlardan foydalaning. O‘zgartirish yoki o‘chirish uchun vazifani oching. Umumiy vazifada makon, ko‘rish huquqi va ijrochini tekshiring.'
   ],
   calendar:['Taqvim',
    '«Oy», «Hafta» yoki «Kun»ni tanlang. Sana yoki strelkalar orqali kerakli kunga o‘ting, keyin tadbir qo‘shing.',
    'Vaqt va vaqt mintaqasini belgilang yoki «Butun kun»ni tanlang. Takrorlanuvchi tadbir uchun takrorlanish tartibi va tugash sanasini tekshiring. O‘zgartirish yoki o‘chirish uchun tadbirni oching.'
   ],
   notes:['Qaydlar',
    '«Qaydlar»ni oching va yangi qayd qo‘shing. Matnni kiriting va saqlang. Telefonda qaydlar «Yana» menyusida bo‘lishi mumkin.',
    'O‘zgartirish yoki o‘chirish uchun qaydni oching. Saqlashdan oldin makon va qaydni kim ko‘rishini tekshiring.'
   ],
   finances:['Moliya, hisoblar va budjetlar',
    '«Hisoblar»da hamyon yoki bank hisobini yarating. Valyuta va boshlang‘ich qoldiqni ko‘rsating. Bu sizning hisob-kitob yozuvlaringiz. Bankdagi pul joyida qoladi.',
    '«Amallar»da yangi amal qo‘shing. Xarajat, daromad yoki o‘tkazmani tanlab, sana, summa va hisobni kiriting. O‘tkazma uchun ikki xil hisob kerak.',
    '«Budjetlar»da chegara, valyuta va davrni belgilang. Har bir valyuta uchun qoldiq va amallarni alohida tekshiring. Kerakli amalni qidiruv, sana yoki hisob filtri orqali toping.'
   ],
   statement:['Bank ko‘chirmasini import qilish',
    'Makonni tekshiring va kerakli valyutada hisob qo‘shing. «Amallar → Ko‘chirmani import qilish»ni ochib, bank faylini tanlang. CSV, XLSX va ayrim matnli PDF fayllar o‘qiladi.',
    'Hisob, valyuta, sanalar, summalarning ishorasi va mos yozuvlarni tekshiring. Kun va oy tartibi noaniq bo‘lsa, oldindan ko‘rishda to‘g‘ri tartibni tanlang. Kerakli amallarni belgilab, tanlanganlarni import qiling.',
    'PDF skanerlangan, parol bilan himoyalangan yoki noto‘g‘ri o‘qilsa, bankdan CSV yoki XLSX yuklang. Qayta importdan oldin «Amallar»dagi natijani tekshiring.'
   ],
   import:['Vazifalar, qaydlar va taqvimni ko‘chirish'],
   family:['Oilaviy makon',
    '«Oila va a’zolar»da oilaviy makon yarating. Katta yoshli a’zoni taklif qiling yoki bola profilini yarating. Katta yoshli a’zo taklifni qabul qilgach kirish huquqiga ega bo‘ladi.',
    'Egasi makon va kirish huquqlarini boshqaradi. Kattalar ruxsat etilgan umumiy yozuvlarni ko‘rishadi. Bolalar o‘z roliga mos tayinlangan yozuvlarni ko‘rishadi.',
    'Yuqorida shaxsiy va oilaviy makonni almashtiring. Umumiy yozuvni saqlashdan oldin uni kimlar ko‘rishini tekshiring. Joriy oilaviy kirish shartlari «Tariflar»da ko‘rsatilgan.'
   ],
   notifications:['Bildirishnomalar',
    '«Profil → Bildirishnomalar»da kerakli eslatmalarni yoqing. Qurilmada brauzer xabarlariga ruxsat bering. Tadbir uchun vaqt mintaqasi va eslatma qancha oldin kelishini tekshiring.',
    'Telegram ulangan bo‘lsa, chatga yuborishga alohida ruxsat bering. Vazifalar, taqvim va budjetlar uchun brauzer, Telegram, ikkisi yoki faqat tarixni tanlang. Budjet chegarasi haqida ogohlantirishni ham yoqish mumkin.',
    'Xabarlar tarixini qo‘ng‘iroq belgisi orqali oching. Xabar tarixda bo‘lsa-yu, ekranga chiqmasa, qurilma ruxsatlarini tekshiring.'
   ],
   security:['Profil va xavfsizlik',
    '«Profil»da pochta va shaxsiy ma’lumotlarni tekshiring. Ko‘rinish sozlamalarida til va mavzuni tanlang. «Qurilmalar va seanslar»da ishlatmaydigan qurilmalar kirishini bekor qiling.',
    '«Hisob va maxfiylik»da ikki bosqichli himoyani sozlang. Zaxira kodlarni xavfsiz joyda saqlang. Parol esdan chiqsa, kirish ekranidagi «Parolni unutdingizmi?»ni tanlang.',
    'Profildagi eksport orqali ruxsat etilgan yozuvlarni yuklab oling. Hisobni o‘chirish va yozuvni tiklash alohida amallar. Tiklash faqat shu bo‘lim mavjud bo‘lsa va yozuvni hali qaytarish mumkin bo‘lsa ishlaydi. Yordam uchun «Qo‘llab-quvvatlash»ni oching.'
   ],
   telegram:['Telegram va Mini App',
    'Pochtangizni tasdiqlang. Saytda «Profil → Bildirishnomalar → Telegram»ni oching, havola yarating va bot bilan shaxsiy chatni ishga tushiring. Chatdagi sakkiz raqamni havola yaratilgan ULADIM oynasiga kiriting. Kod o‘n daqiqa amal qiladi. Telegram sozlamasi ko‘rinmasa, ulash hozircha mavjud emas.',
    'Bot menyusi yoki yangi xabardagi «ULADIMni ochish»ni bosing. Aloqa faol bo‘lsa, Mini App hisobingizni darhol ochadi. Eski havola kirish shaklini ochsa, botga /start uladim_open yuborib, yangi chat tugmasini bosing.',
    'Chatdagi /task va undan keyingi matn shaxsiy vazifa yaratadi. Vazifa, qayd va taqvimga ruxsat bersangiz, /tasks oltitagacha bajarilmagan vazifani tugmalari bilan ko‘rsatadi, /note va matn qayd saqlaydi, /notes so‘nggi qaydlarni, /calendar esa yetti kunlik tadbirlarni ko‘rsatadi.',
    '/balance va /transactions uchun moliyani ko‘rishga alohida ruxsat bering. Xarajat va daromad yozish uchun «Telegramda moliya»ni yoqing va shaxsiy hisoblarni sozlang. Masalan, «qahva 30 000 UZS» yoki «+50 000 UZS». Summa, tur va hisobni tekshiring. To‘lov noaniq bo‘lsa, hisobni tanlang va tasdiqlang. Moliya yoqilganida vazifani /task bilan boshlang.',
    'Tezkor rejimda avtomatik saqlash yoqilgan va valyuta hisobga mos bo‘lsa, aniq xarajat yoki daromad darhol saqlanishi mumkin. Batafsil rejimda toifa, to‘lov usuli va hisobni tanlab, tasdiqlang.',
    'Oilaviy ishlar, yozuvlarni tahrirlash va tadbir yaratish uchun Mini Appni ishlating. /family, /event, /import va /export kerakli bo‘limni ochadi. Telegramda fayl tanlanmasa yoki yuklanmasa, «Brauzerda ochish»ni bosing. Aloqani uzish uchun ULADIM sozlamalaridan foydalaning yoki /disconnect yuboring. Buyruq chatni darhol uzadi. Oldin yuborilgan xabarlarni Telegramda o‘chirish mumkin.'
   ],
   services:['Takliflar, tariflar va yordam',
    'ULADIMni ulashish uchun «Profil → Do‘stlarni taklif qilish»ni oching va havolangizni nusxalang. Oilaviy yozuvlarni ulashish uchun oila bo‘limidan alohida taklif yuboring.',
    'Joriy shartlarni «Tariflar»da ko‘ring. Yordam uchun profil ichidagi qo‘llab-quvvatlash bo‘limini oching. Nima qilganingizni va xato xabarini yozing. Javoblarni shu bo‘limdan tekshiring.'
   ],
   installation:['Brauzer va Android',
    'Telefon, planshet yoki kompyuterda saytni oching. Brauzer menyusidan bosh ekranga belgi qo‘shish mumkin. iPhone va iPad uchun alohida ilova hozircha yo‘q.',
    'Android uchun o‘rnatish sahifasidagi APK yuklash tugmasi mavjud bo‘lsa, uni bosing. Yuklangan faylni telefonda oching. Yangilanishni mavjud ilova ustidan o‘rnating.',
    'Har bir qurilmada hisob va makonni tekshiring. Yozuvlarni qurilmalar o‘rtasida yangilash uchun internet kerak. Androidga kirish faqat qurilmada saqlangan barcha yozuvlarni o‘z-o‘zidan ko‘chirmaydi. Ko‘chirishdan oldin zaxira nusxa oling.'
   ]
  }
 },
 'uz-Cyrl':{
  title:'ULADIM қўлланмаси', lead:'Битта ишдан бошланг. Браузер, Android ва Telegram учун йўл-йўриқлар шу ерда.',
  contents:'Мундарижа', open:'ULADIMни очиш', signIn:'Кириш ёки рўйхатдан ўтиш', download:'Иловалар ва ўрнатиш',
  topics:{
   'first-record':['Ишни бошлаш'],
   account:['Рўйхатдан ўтиш ва кириш',
    '«Кириш»ни босинг. Янги ҳисоб учун «Ҳисоб яратиш»ни танланг, электрон почтангиз ва паролингизни киритинг. Хатдаги код билан почтангизни тасдиқланг. Рўйхатдан ўтиш таклиф билан бўлса, таклифнома керак.',
    'Аввалги ёзувларингизни кўриш учун ўша почта билан киринг. Google тугмаси мавжуд бўлса, олдин ишлатган Google ҳисобини танланг. Икки босқичли ҳимоя ёқилган бўлса, тасдиқлаш иловасидаги кодни киритинг.',
    'Киришнинг қўшимча усулини ҳисобингиздаги «Профил → Ҳисоб ва махфийлик» бўлимида уланг. Telegram орқали кириш чатни улашдан алоҳида. ULADIM пароли керак бўлса ва аввал фақат Google билан кирган бўлсангиз, тасдиқланган почта учун «Паролни унутдингизми?» орқали парол яратинг.'
   ],
   today:['Бугун',
    '«Бугун»ни очинг ва юқоридаги макон номини текширинг. Шу макондаги яқин тадбирлар, вазифалар, қайдлар ва қисқа молиявий хулоса кўринади.',
    'Тезкор майдонга вазифа номини ёзинг ёки тўлиқ шакл учун «Вазифа қўшиш»ни босинг. Давом этиш учун ёзувни ёки менюдан керакли бўлимни очинг.'
   ],
   tasks:['Вазифалар',
    '«Вазифалар»ни очиб, «Вазифа қўшиш»ни босинг. Номини ёзинг. Керак бўлса муддат ва тафсилотларни киритиб, сақланг.',
    'Бажарилган вазифани рўйхатда белгиланг. Қидирув ёки фильтрлардан фойдаланинг. Ўзгартириш ёки ўчириш учун вазифани очинг. Умумий вазифада макон, кўриш ҳуқуқи ва ижрочини текширинг.'
   ],
   calendar:['Тақвим',
    '«Ой», «Ҳафта» ёки «Кун»ни танланг. Сана ёки стрелкалар орқали керакли кунга ўтинг, кейин тадбир қўшинг.',
    'Вақт ва вақт минтақасини белгиланг ёки «Бутун кун»ни танланг. Такрорланувчи тадбир учун такрорланиш тартиби ва тугаш санасини текширинг. Ўзгартириш ёки ўчириш учун тадбирни очинг.'
   ],
   notes:['Қайдлар',
    '«Қайдлар»ни очинг ва янги қайд қўшинг. Матнни киритинг ва сақланг. Телефонда қайдлар «Яна» менюсида бўлиши мумкин.',
    'Ўзгартириш ёки ўчириш учун қайдни очинг. Сақлашдан олдин макон ва қайдни ким кўришини текширинг.'
   ],
   finances:['Молия, ҳисоблар ва бюджетлар',
    '«Ҳисоблар»да ҳамён ёки банк ҳисобини яратинг. Валюта ва бошланғич қолдиқни кўрсатинг. Бу сизнинг ҳисоб-китоб ёзувларингиз. Банкдаги пул жойида қолади.',
    '«Амаллар»да янги амал қўшинг. Харажат, даромад ёки ўтказмани танлаб, сана, сумма ва ҳисобни киритинг. Ўтказма учун икки хил ҳисоб керак.',
    '«Бюджетлар»да чегара, валюта ва даврни белгиланг. Ҳар бир валюта учун қолдиқ ва амалларни алоҳида текширинг. Керакли амални қидирув, сана ёки ҳисоб фильтри орқали топинг.'
   ],
   statement:['Банк кўчирмасини импорт қилиш',
    'Маконни текширинг ва керакли валютада ҳисоб қўшинг. «Амаллар → Кўчирмани импорт қилиш»ни очиб, банк файлини танланг. CSV, XLSX ва айрим матнли PDF файллар ўқилади.',
    'Ҳисоб, валюта, саналар, суммаларнинг ишораси ва мос ёзувларни текширинг. Кун ва ой тартиби ноаниқ бўлса, олдиндан кўришда тўғри тартибни танланг. Керакли амалларни белгилаб, танланганларни импорт қилинг.',
    'PDF сканерланган, парол билан ҳимояланган ёки нотўғри ўқилса, банкдан CSV ёки XLSX юкланг. Қайта импортдан олдин «Амаллар»даги натижани текширинг.'
   ],
   import:['Вазифалар, қайдлар ва тақвимни кўчириш'],
   family:['Оилавий макон',
    '«Оила ва аъзолар»да оилавий макон яратинг. Катта ёшли аъзони таклиф қилинг ёки бола профилини яратинг. Катта ёшли аъзо таклифни қабул қилгач кириш ҳуқуқига эга бўлади.',
    'Эгаси макон ва кириш ҳуқуқларини бошқаради. Катталар рухсат этилган умумий ёзувларни кўришади. Болалар ўз ролига мос тайинланган ёзувларни кўришади.',
    'Юқорида шахсий ва оилавий маконни алмаштиринг. Умумий ёзувни сақлашдан олдин уни кимлар кўришини текширинг. Жорий оилавий кириш шартлари «Тарифлар»да кўрсатилган.'
   ],
   notifications:['Билдиришномалар',
    '«Профил → Билдиришномалар»да керакли эслатмаларни ёқинг. Қурилмада браузер хабарларига рухсат беринг. Тадбир учун вақт минтақаси ва эслатма қанча олдин келишини текширинг.',
    'Telegram уланган бўлса, чатга юборишга алоҳида рухсат беринг. Вазифалар, тақвим ва бюджетлар учун браузер, Telegram, иккиси ёки фақат тарихни танланг. Бюджет чегараси ҳақида огоҳлантиришни ҳам ёқиш мумкин.',
    'Хабарлар тарихини қўнғироқ белгиси орқали очинг. Хабар тарихда бўлса-ю, экранга чиқмаса, қурилма рухсатларини текширинг.'
   ],
   security:['Профил ва хавфсизлик',
    '«Профил»да почта ва шахсий маълумотларни текширинг. Кўриниш созламаларида тил ва мавзуни танланг. «Қурилмалар ва сеанслар»да ишлатмайдиган қурилмалар киришини бекор қилинг.',
    '«Ҳисоб ва махфийлик»да икки босқичли ҳимояни созланг. Захира кодларни хавфсиз жойда сақланг. Парол эсдан чиқса, кириш экранидаги «Паролни унутдингизми?»ни танланг.',
    'Профилдаги экспорт орқали рухсат этилган ёзувларни юклаб олинг. Ҳисобни ўчириш ва ёзувни тиклаш алоҳида амаллар. Тиклаш фақат шу бўлим мавжуд бўлса ва ёзувни ҳали қайтариш мумкин бўлса ишлайди. Ёрдам учун «Қўллаб-қувватлаш»ни очинг.'
   ],
   telegram:['Telegram ва Mini App',
    'Почтангизни тасдиқланг. Сайтда «Профил → Билдиришномалар → Telegram»ни очинг, ҳавола яратинг ва бот билан шахсий чатни ишга туширинг. Чатдаги саккиз рақамни ҳавола яратилган ULADIM ойнасига киритинг. Код ўн дақиқа амал қилади. Telegram созламаси кўринмаса, улаш ҳозирча мавжуд эмас.',
    'Бот менюси ёки янги хабардаги «ULADIMни очиш»ни босинг. Алоқа фаол бўлса, Mini App ҳисобингизни дарҳол очади. Эски ҳавола кириш шаклини очса, ботга /start uladim_open юбориб, янги чат тугмасини босинг.',
    'Чатдаги /task ва ундан кейинги матн шахсий вазифа яратади. Вазифа, қайд ва тақвимга рухсат берсангиз, /tasks олтитагача бажарилмаган вазифани тугмалари билан кўрсатади, /note ва матн қайд сақлайди, /notes сўнгги қайдларни, /calendar эса етти кунлик тадбирларни кўрсатади.',
    '/balance ва /transactions учун молияни кўришга алоҳида рухсат беринг. Харажат ва даромад ёзиш учун «Telegramда молия»ни ёқинг ва шахсий ҳисобларни созланг. Масалан, «қаҳва 30 000 UZS» ёки «+50 000 UZS». Сумма, тур ва ҳисобни текширинг. Тўлов ноаниқ бўлса, ҳисобни танланг ва тасдиқланг. Молия ёқилганида вазифани /task билан бошланг.',
    'Тезкор режимда автоматик сақлаш ёқилган ва валюта ҳисобга мос бўлса, аниқ харажат ёки даромад дарҳол сақланиши мумкин. Батафсил режимда тоифа, тўлов усули ва ҳисобни танлаб, тасдиқланг.',
    'Оилавий ишлар, ёзувларни таҳрирлаш ва тадбир яратиш учун Mini Appни ишлатинг. /family, /event, /import ва /export керакли бўлимни очади. Telegramда файл танланмаса ёки юкланмаса, «Браузерда очиш»ни босинг. Алоқани узиш учун ULADIM созламаларидан фойдаланинг ёки /disconnect юборинг. Буйруқ чатни дарҳол узади. Олдин юборилган хабарларни Telegramда ўчириш мумкин.'
   ],
   services:['Таклифлар, тарифлар ва ёрдам',
    'ULADIMни улашиш учун «Профил → Дўстларни таклиф қилиш»ни очинг ва ҳаволангизни нусхаланг. Оилавий ёзувларни улашиш учун оила бўлимидан алоҳида таклиф юборинг.',
    'Жорий шартларни «Тарифлар»да кўринг. Ёрдам учун профил ичидаги қўллаб-қувватлаш бўлимини очинг. Нима қилганингизни ва хато хабарини ёзинг. Жавобларни шу бўлимдан текширинг.'
   ],
   installation:['Браузер ва Android',
    'Телефон, планшет ёки компьютерда сайтни очинг. Браузер менюсидан бош экранга белги қўшиш мумкин. iPhone ва iPad учун алоҳида илова ҳозирча йўқ.',
    'Android учун ўрнатиш саҳифасидаги APK юклаш тугмаси мавжуд бўлса, уни босинг. Юкланган файлни телефонда очинг. Янгиланишни мавжуд илова устидан ўрнатинг.',
    'Ҳар бир қурилмада ҳисоб ва маконни текширинг. Ёзувларни қурилмалар ўртасида янгилаш учун интернет керак. Androidга кириш фақат қурилмада сақланган барча ёзувларни ўз-ўзидан кўчирмайди. Кўчиришдан олдин захира нусха олинг.'
   ]
  }
 }
};
